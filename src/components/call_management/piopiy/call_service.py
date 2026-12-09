"""Piopiy (TeleCMI v3 AI-agent) outbound call control for Talko.

Talks to Piopiy's v3 AI-agent API (rest.piopiy.com/v3) — a self-hosted-agent
product distinct from TeleCMI's v2 click-to-call API, should Talko ever add
that separately. Hangup/transfer and outbound origination mirror
holler-service's own ``PiopiyCallHandler`` (confirmed directly against the
installed piopiy_agent.control SDK and TeleCMI support's own docs there):
outbound calls for a connected worker (TalkoPiopiyRunner, see
src/components/pstn/providers/piopiy/worker.py) go to POST
/v3/voice/agent/call — Piopiy reserves a connected worker before dialing, so
with no worker connected it 403s and places no call. Do NOT use
/v3/voice/ai/call: it returns 200 call_queued but never dispatches to a
self-hosted worker.

Vendor configuration:
    generic_url_handler.call_api.auth_credentials.token      (required)
    generic_url_handler.call_api.api_url                     (optional, defaults to rest.piopiy.com/v3)

agent_id is NOT read from vendor_config — a Piopiy account can have several
AI agents, so it's per-DID (TalkoPhoneNumberManagement.vendor_agent_id), not
per-account. make_call() receives it as a parameter, resolved by the caller
(TalkoCallService.initiate_call) from the DID being used for this call.
"""

import re
from typing import Any

import httpx

from src.components.call_management.handlers.base_handler import TalkoVendorCallHandler
from src.core.environment import TalkoENV

_DEFAULT_API_URL = "https://rest.piopiy.com/v3"
_CALLER_ID_RE = re.compile(r"^[1-9][0-9]{6,15}$")

# Extra seconds Piopiy's hard cap allows past the call's own limit, so
# voiceai's max-duration watchdog (if any) ends the call first; Piopiy's
# cap is only the backstop.
PIOPIY_MAX_DURATION_GRACE_SEC = 30


def resolve_max_duration_sec(context_data: dict[str, Any] | None) -> int:
    """Piopiy max_duration_sec for one call.

    Uses the call's own max_call_duration_seconds (campaigns put it in
    context_data) plus a short grace, so a campaign allowing 20 minutes
    isn't cut by the global default (600s) and a 2-minute campaign isn't
    left running to 10 if the agent's own watchdog never fires. Falls back
    to TalkoENV.PIOPIY_MAX_DURATION_SEC when the call has no (valid) limit
    of its own.
    """
    raw = (context_data or {}).get("max_call_duration_seconds")
    try:
        limit = int(raw)
    except (TypeError, ValueError):
        return int(TalkoENV.PIOPIY_MAX_DURATION_SEC)
    if limit <= 0:
        return int(TalkoENV.PIOPIY_MAX_DURATION_SEC)
    return limit + PIOPIY_MAX_DURATION_GRACE_SEC


class TalkoPiopiyCallHandler(TalkoVendorCallHandler):
    """Outbound call placement plus live-call control for Piopiy AI calls."""

    def _headers(self) -> dict[str, str]:
        auth_credentials: dict[str, Any] = self.config.get("auth_credentials", {})
        token = auth_credentials.get("token")
        if not token:
            raise ValueError(
                "Piopiy auth token must be configured in generic_url_handler.call_api.auth_credentials.token"
            )
        return {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }

    def _api_url(self) -> str:
        return str(self.config.get("api_url") or _DEFAULT_API_URL).rstrip("/")

    async def make_call(
        self,
        to_number: str,
        from_number: str,
        call_url: str | None,
        agent_number: str | None,
        enable_ai_bridge: bool = False,
        vendor_agent_id: str | None = None,
        max_duration_sec: int | None = None,
    ) -> dict:
        """Place an outbound AI-agent call.

        max_duration_sec: Piopiy's own hard cap for this call (see
        resolve_max_duration_sec); None = TalkoENV.PIOPIY_MAX_DURATION_SEC.

        Confirmed schema: POST /v3/voice/agent/call with caller_id,
        to_number, agent_id (Piopiy's own AI agent UUID — see module
        docstring) and options {max_duration_sec, record, ring_timeout_sec},
        plus optional cdr_url/event_url. Response is
        {"request": "<uuid>", "message": "..."}; the actual call_id only
        arrives later, in the first event on event_url, so it is NOT
        available to return here.

        enable_ai_bridge is accepted (and ignored) only for interface
        compatibility with TalkoCallService.initiate_call, which always
        passes it to every vendor handler's make_call — a Piopiy call is
        inherently AI-agent calling, so there is no non-AI-bridge mode here.

        call_url and agent_number are accepted for TalkoVendorCallHandler
        interface compatibility only — Piopiy has no call-flow-URL concept
        and no human-agent routing for AI calls.

        vendor_agent_id is the Piopiy AI agent UUID for the DID being used
        (from_number) — resolved by the caller from
        TalkoPhoneNumberManagement.vendor_agent_id.
        """
        if not vendor_agent_id:
            raise ValueError(
                f"No vendor_agent_id configured for DID {from_number!r} — set "
                "TalkoPhoneNumberManagement.vendor_agent_id for this number"
            )
        caller_id = self._normalize_caller_number(from_number)
        destination = self._normalize_caller_number(to_number)
        if not caller_id:
            raise ValueError(f"Piopiy caller_id (from_number) is invalid: {from_number!r}")
        if not destination:
            raise ValueError(f"Piopiy to_number is invalid: {to_number!r}")

        body: dict[str, Any] = {
            "caller_id": caller_id,
            "to_number": destination,
            "agent_id": vendor_agent_id,
            "options": {
                "max_duration_sec": max_duration_sec or TalkoENV.PIOPIY_MAX_DURATION_SEC,
                "record": TalkoENV.PIOPIY_RECORD,
                "ring_timeout_sec": TalkoENV.PIOPIY_RING_TIMEOUT_SEC,
            },
        }
        base_url = (TalkoENV.TALKO_PUBLIC_BASE_URL or "").rstrip("/")
        if base_url:
            body["cdr_url"] = f"{base_url}/call/webhook?vendor={self.vendor_type}&type=cdr"
            body["event_url"] = f"{base_url}/call/webhook?vendor={self.vendor_type}&type=event"
        else:
            self.logger.warning(
                "[PIOPIY][MAKE_CALL] TALKO_PUBLIC_BASE_URL not configured — placing call without "
                "cdr_url/event_url; Piopiy's account-level webhook config (if set) is the only way "
                "we'll hear from this call"
            )

        headers = self._headers()
        endpoint = f"{self._api_url()}/voice/agent/call"
        self.logger.info(f"[PIOPIY][MAKE_CALL] POST {endpoint} agent_id={vendor_agent_id} to_suffix={destination[-4:]}")
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.post(endpoint, json=body, headers=headers)
                self.logger.info(f"[PIOPIY][MAKE_CALL] HTTP status={response.status_code}")
                try:
                    response_data: Any = response.json()
                except ValueError:
                    response_data = {"raw": response.text}
        except httpx.HTTPError as exc:
            self.logger.error(f"[PIOPIY][MAKE_CALL] HTTP/network failure: {exc}")
            raise ValueError("Piopiy outbound call request failed") from exc

        if response.status_code >= 400:
            message = (
                (response_data.get("message") or response_data.get("error")) if isinstance(response_data, dict) else None
            ) or str(response_data)
            self.logger.error(f"[PIOPIY][MAKE_CALL] rejected status={response.status_code} message={message}")
            raise ValueError(f"Piopiy outbound call failed (HTTP {response.status_code}): {message}")

        request_id = (
            str(response_data.get("request")) if isinstance(response_data, dict) and response_data.get("request") else None
        )
        if not request_id:
            self.logger.error(f"[PIOPIY][MAKE_CALL] accepted response missing 'request' id: {response_data}")
            raise ValueError("Piopiy accepted the call but returned no request id to correlate it")

        self.logger.info(f"[PIOPIY][MAKE_CALL] accepted request_id={request_id}")
        # TalkoCallService expects status/call_id in the vendor response.
        # request_id IS the correlation id until the real call_id arrives on
        # event_url's first event.
        return {
            "status": "initiated",
            "call_id": request_id,
            "request_id": request_id,
            "message": str(response_data.get("message") if isinstance(response_data, dict) else "") or "call_queued",
        }

    @staticmethod
    def _normalize_caller_number(number: str | None) -> str | None:
        """Piopiy requires digits-only, no leading zero, 7-16 digits (no '+')."""
        if not number:
            return None
        digits = "".join(character for character in str(number) if character.isdigit())
        digits = digits.lstrip("0") or digits
        return digits if _CALLER_ID_RE.match(digits) else None

    async def hangup_call(self, call_id: str) -> dict:
        """End a live Piopiy call. Confirmed: POST /v3/calls/{call_id}/actions/hangup."""
        return await self._action(call_id, "hangup", {"cause": "normal", "reason": "operator_hangup"})

    async def transfer_call(self, call_id: str, destination_number: str) -> dict:
        """Warm-transfer the caller to a human via Piopiy's own call-control API.

        Confirmed: POST /v3/calls/{call_id}/actions/transfer. Warm transfer
        (ring a human while the caller stays with the agent, bridge on
        answer), so an unanswered/failed transfer leaves the caller talking
        to the agent instead of silence. This is REST call-control only —
        distinct from (and unrelated to) the AI-agent voice-protocol
        transfer feature, which is explicitly deferred (see the Piopiy plan).
        """
        if not destination_number:
            raise ValueError("destination_number is required for Piopiy transfer")
        return await self._action(call_id, "transfer", {"to_number": str(destination_number).strip()})

    async def _action(self, call_id: str, action: str, body: dict[str, Any]) -> dict:
        if not call_id:
            raise ValueError(f"Piopiy call_id is required for {action}")
        headers = self._headers()
        endpoint = f"{self._api_url()}/calls/{call_id}/actions/{action}"
        self.logger.info(f"[PIOPIY][{action.upper()}] POST {endpoint}")
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.post(endpoint, json=body, headers=headers)
                self.logger.info(f"[PIOPIY][{action.upper()}] HTTP status={response.status_code}")
                try:
                    response_data: Any = response.json()
                except ValueError:
                    response_data = {"raw": response.text}
        except httpx.HTTPError as exc:
            self.logger.error(f"[PIOPIY][{action.upper()}] HTTP/network failure: {exc}")
            raise ValueError(f"Piopiy {action} request failed") from exc

        if response.status_code >= 400:
            message = (response_data.get("message") if isinstance(response_data, dict) else None) or str(response_data)
            self.logger.error(
                f"[PIOPIY][{action.upper()}] rejected call_id={call_id} status={response.status_code} message={message}"
            )
            raise ValueError(f"Piopiy {action} failed (HTTP {response.status_code}): {message}")

        result: dict[str, Any] = {"success": True, "call_id": call_id}
        if isinstance(response_data, dict) and response_data.get("request_id"):
            result["request_id"] = str(response_data["request_id"])
        return result
