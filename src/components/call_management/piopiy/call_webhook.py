"""Piopiy CDR/event webhook ingestion for Talko.

TeleCMI's account-level CDR webhook (dashboard: Settings -> Developer ->
Webhooks) lands here via the generic POST /call/webhook?vendor=piopiy&type=cdr
route — see TalkoVendorCDRGateway. Schema mirrors holler-service's own
``PiopiyWebhookHandler`` (confirmed directly from TeleCMI support's sample
plus a real captured delivery there; a real call produces one POST per call
"leg", e.g. "ai" and "a"):
    {
      "call_id": "...", "conversation_id": "...", "request_id": "...",
      "leg": "ai" | "a", "direction": "outbound" | "inbound",
      "duration": 32, "status": "answered",
      "disconnect_info": {
        "hangup_cause": "NORMAL_CLEARING",
        "disconnected_by": "REMOTE_PARTY" | "LOCAL_PARTY", ...
      },
      "caller_id": "<our DID>", "to": "<customer number>", "agent_id": "...",
      "recording": {"enabled": true, "file_name": "...", "file_url": "..."}
    }
"request_id" (present on some leg deliveries, not all) matches the exact
call_id TalkoCallService.initiate_call assigned when it first placed the
call — the only reliable identifier for an outbound call, since Piopiy's own
call.call_id is empty at bot() dispatch time for outbound.

Identifier resolution: request_id -> call_id (top level), both matched
against the CDR's own call_id field. Unlike holler-service, there is no
DID+customer fallback here yet (TalkoCallRepository has no equivalent
lookup) — a leg delivery carrying neither id is logged and ignored rather
than silently guessed at. In practice the "a" leg (which carries the core
outcome fields) reliably carries request_id; only the "ai" leg's
recording-only data would be missed by this gap.

Relays every WEBHOOK-sourced delivery on to voiceai's own generic PSTN CDR
webhook (_relay_to_voiceai) once correlated — never for API-polled payloads
(process_cdr_api_payload): those are reconciliation reads, not a live
delivery voiceai needs to react to.
"""

from typing import Any

from src.components.call_management.constant import API, WEBHOOK
from src.components.call_management.handlers.webhook_base_handler import TalkoWebhookHandler
from src.components.call_management.messages import WEBHOOK_PAYLOAD_MISSING
from src.components.partner_webhook.publisher import publish_call_completed
from src.exceptions import TalkoBadRequestError

_LIKELY_STATUS_KEYS = ("status", "call_status", "event")
_LIKELY_DURATION_KEYS = ("duration", "call_duration", "total_call_duration", "answeredsec")
_ANSWERED_STATUSES = {"answered", "completed", "ended", "success"}
_FAILED_STATUSES = {"failed", "no_answer", "no-answer", "busy", "missed", "rejected"}

_DISCONNECTED_BY_TO_HANGUP_BY = {
    "REMOTE_PARTY": "caller",
    "LOCAL_PARTY": "agent",
}


class TalkoPiopiyWebhookHandler(TalkoWebhookHandler):
    """Ingests both Piopiy CDR and live-event POSTs — see module docstring
    for why one handler covers both rather than two schema-specific ones.
    """

    async def process_webhook(self, payload: dict[str, Any]) -> dict[str, str]:
        return await self._process_payload(payload, source=WEBHOOK)

    async def process_cdr_api_payload(
        self, payload: dict[str, Any], call_id: str | None = None, uuid: str | None = None
    ) -> dict[str, str]:
        return await self._process_payload(payload, source=API, call_id=call_id)

    async def _process_payload(
        self, payload: dict[str, Any], source: str = WEBHOOK, call_id: str | None = None
    ) -> dict[str, Any]:
        if not isinstance(payload, dict) or not payload:
            self.logger.warning("[PIOPIY][WEBHOOK] empty/invalid payload")
            raise TalkoBadRequestError(WEBHOOK_PAYLOAD_MISSING)

        identifier: str | None = call_id
        cdr: dict[str, Any] | None = None

        if identifier:
            cdr = await self.call_repository.get_cdr_by_call_id_or_uuid(str(identifier), None)
        else:
            for key in ("request_id", "call_id"):
                candidate = payload.get(key)
                if not candidate:
                    continue
                identifier = identifier or str(candidate)
                cdr = await self.call_repository.get_cdr_by_call_id_or_uuid(str(candidate), None)
                if cdr:
                    identifier = str(candidate)
                    break

        self.logger.info(f"[PIOPIY][WEBHOOK] received identifier={identifier} fields={sorted(payload.keys())}")

        if not cdr:
            self.logger.warning(f"[PIOPIY][WEBHOOK] no CDR matched identifier={identifier} fields={sorted(payload.keys())}")
            return {"status": "ignored", "reason": "cdr_not_found", "call_id": str(identifier or "")}

        updates = self._build_updates(payload, cdr)
        try:
            modified = await self.call_repository.update_cdr(str(cdr["_id"]), updates)
        except Exception as exc:
            self.logger.error(f"[PIOPIY][WEBHOOK] CDR update failed cdr_id={cdr.get('_id')} error={exc!r}")
            raise
        self.logger.info(
            f"[PIOPIY][WEBHOOK] processed identifier={identifier} cdr_id={cdr.get('_id')} "
            f"modified={modified} fields={sorted(updates.keys())}"
        )

        if source == WEBHOOK:
            partner_id = cdr.get("partner_id")
            if partner_id:
                await self._relay_to_voiceai(
                    {
                        "vendor": self.vendor_type,
                        "call_id": cdr.get("call_id") or str(identifier or ""),
                        "partner_id": partner_id,
                        "did_number": cdr.get("did_number"),
                        "phone": cdr.get("customer"),
                        "duration_seconds": updates.get("total_call_duration"),
                        "hangup_by": updates.get("hangup_by"),
                        "call_status": updates.get("call_status"),
                        "hangup_cause": updates.get("hangup_cause"),
                        "call_recording": updates.get("call_recording"),
                        "call_date_time": self._extract_call_date_time(payload, cdr),
                    }
                )
                # Push the signed partner webhook (campaign engines learn the result at once). Fires
                # only on the delivery that first makes the call final, so extra legs send nothing.
                publish_call_completed(partner_id, cdr, updates, self.logger)

        return {"status": "success", "call_id": str(identifier or ""), "updated": "true" if modified else "false"}

    def _build_updates(self, payload: dict[str, Any], cdr: dict[str, Any]) -> dict[str, Any]:
        existing_vendor_data = cdr.get("vendor_data") or {}
        existing_piopiy_data = existing_vendor_data.get("piopiy") or {}
        updates: dict[str, Any] = {
            "vendor_data": {**existing_vendor_data, "piopiy": {**existing_piopiy_data, "last_raw_event": payload}},
            "updated_at": self.datetime_util.get_current_time(),
        }

        status_value = self._first_present(payload, _LIKELY_STATUS_KEYS)
        if status_value:
            normalized = str(status_value).strip().lower().replace(" ", "_")
            existing_overall = str(cdr.get("call_status") or "").strip().lower()
            if existing_overall not in _ANSWERED_STATUSES | _FAILED_STATUSES:
                if normalized in _ANSWERED_STATUSES:
                    updates["call_status"] = "answered"
                    updates["customer_status"] = "answered"
                    updates["call_connected"] = True
                elif normalized in _FAILED_STATUSES:
                    updates["call_status"] = "missed"
                    updates["customer_status"] = normalized
                    updates["call_connected"] = False

        duration_value = self._first_present(payload, _LIKELY_DURATION_KEYS)
        if duration_value is not None:
            try:
                duration_int = int(duration_value)
            except (TypeError, ValueError):
                duration_int = None
            if duration_int is not None:
                updates["total_call_duration"] = duration_int
                updates["call_duration"] = duration_int
                updates["talk_time"] = duration_int
                updates["answered_seconds"] = duration_int

        if "call_status" not in updates:
            # Piopiy's real per-leg CDR payload doesn't reliably carry a
            # "status" value in the vocabulary above — fall back to
            # deriving it from duration instead of leaving it blank.
            existing_overall = str(cdr.get("call_status") or "").strip().lower()
            if existing_overall not in _ANSWERED_STATUSES | _FAILED_STATUSES:
                duration_for_status = updates.get("total_call_duration")
                if duration_for_status is not None:
                    if duration_for_status > 0:
                        updates["call_status"] = "answered"
                        updates["customer_status"] = "answered"
                        updates["call_connected"] = True
                    else:
                        updates["call_status"] = "missed"
                        updates["customer_status"] = "no_answer"
                        updates["call_connected"] = False

        disconnect_info = payload.get("disconnect_info")
        if isinstance(disconnect_info, dict):
            hangup_cause = disconnect_info.get("hangup_cause")
            if hangup_cause:
                updates["hangup_cause"] = str(hangup_cause)
            hangup_by = _DISCONNECTED_BY_TO_HANGUP_BY.get(disconnect_info.get("disconnected_by"))
            if hangup_by:
                updates["hangup_by"] = hangup_by

        # Recording is only populated on the "ai" leg delivery, per TeleCMI.
        if payload.get("leg") == "ai":
            recording = payload.get("recording")
            if isinstance(recording, dict) and recording.get("enabled"):
                file_url = recording.get("file_url")
                if file_url:
                    updates["call_recording"] = str(file_url)

        return updates

    @staticmethod
    def _first_present(payload: dict[str, Any], keys: tuple) -> Any:
        for key in keys:
            value = payload.get(key)
            if value not in (None, ""):
                return value
        return None

    @staticmethod
    def _extract_call_date_time(payload: dict[str, Any], cdr: dict[str, Any]) -> int | None:
        """Epoch milliseconds voiceai expects. Prefers Piopiy's own real
        call-start timestamp; falls back to this CDR's own date_time."""
        timestamps = payload.get("timestamps")
        if isinstance(timestamps, dict):
            start = timestamps.get("start")
            if isinstance(start, dict):
                utc_ms = start.get("utc_ms")
                if isinstance(utc_ms, (int, float)):
                    return int(utc_ms)
        raw_date_time = cdr.get("date_time")
        if isinstance(raw_date_time, (int, float)):
            return int(raw_date_time) if raw_date_time > 10**12 else int(raw_date_time) * 1000
        return None
