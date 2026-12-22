from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.components.call_management.piopiy.call_webhook import TalkoPiopiyWebhookHandler
from src.exceptions import TalkoBadRequestError


def _make_handler():
    logger = MagicMock()
    call_repository = AsyncMock()
    handler = TalkoPiopiyWebhookHandler(logger, call_repository, "piopiy")
    handler.datetime_util = MagicMock()
    handler.datetime_util.get_current_time.return_value = "TIME"
    return handler, call_repository


@pytest.mark.asyncio
class TestPiopiyWebhookHandler:
    async def test_rejects_empty_payload(self):
        handler, _ = _make_handler()
        with pytest.raises(TalkoBadRequestError):
            await handler.process_webhook({})

    async def test_cdr_not_found_is_ignored_not_raised(self):
        handler, call_repository = _make_handler()
        call_repository.get_cdr_by_call_id_or_uuid.return_value = None

        result = await handler.process_webhook({"request_id": "req-999"})

        assert result == {"status": "ignored", "reason": "cdr_not_found", "call_id": "req-999"}
        call_repository.update_cdr.assert_not_awaited()

    async def test_matches_by_request_id_and_updates_cdr(self):
        handler, call_repository = _make_handler()
        call_repository.get_cdr_by_call_id_or_uuid.return_value = {
            "_id": "cdr-1",
            "call_id": "req-123",
            "partner_id": 101,
            "did_number": "911234567890",
            "customer": "919876543210",
            "call_status": "initiated",
        }
        call_repository.update_cdr.return_value = True

        payload = {
            "request_id": "req-123",
            "leg": "a",
            "duration": 42,
            "status": "answered",
            "disconnect_info": {"hangup_cause": "NORMAL_CLEARING", "disconnected_by": "REMOTE_PARTY"},
        }

        result = await handler.process_webhook(payload)

        assert result["status"] == "success"
        assert result["call_id"] == "req-123"
        call_repository.update_cdr.assert_awaited_once()
        cdr_id, updates = call_repository.update_cdr.call_args[0]
        assert cdr_id == "cdr-1"
        assert updates["total_call_duration"] == 42
        assert updates["call_status"] == "answered"
        assert updates["hangup_cause"] == "NORMAL_CLEARING"
        assert updates["hangup_by"] == "caller"

    async def test_zero_duration_derives_missed_status(self):
        handler, call_repository = _make_handler()
        call_repository.get_cdr_by_call_id_or_uuid.return_value = {
            "_id": "cdr-1",
            "call_id": "req-123",
            "partner_id": 101,
            "call_status": "initiated",
        }
        call_repository.update_cdr.return_value = True

        payload = {"request_id": "req-123", "leg": "a", "duration": 0}
        await handler.process_webhook(payload)

        _, updates = call_repository.update_cdr.call_args[0]
        assert updates["call_status"] == "missed"
        assert updates["call_connected"] is False

    async def test_recording_only_applied_on_ai_leg(self):
        handler, call_repository = _make_handler()
        call_repository.get_cdr_by_call_id_or_uuid.return_value = {
            "_id": "cdr-1",
            "call_id": "req-123",
            "partner_id": 101,
            "call_status": "answered",
        }
        call_repository.update_cdr.return_value = True

        payload = {
            "request_id": "req-123",
            "leg": "ai",
            "recording": {"enabled": True, "file_url": "https://piopiy.example/rec.wav"},
        }
        await handler.process_webhook(payload)

        _, updates = call_repository.update_cdr.call_args[0]
        assert updates["call_recording"] == "https://piopiy.example/rec.wav"

    async def test_api_payload_never_relays(self):
        handler, call_repository = _make_handler()
        call_repository.get_cdr_by_call_id_or_uuid.return_value = {
            "_id": "cdr-1",
            "call_id": "req-123",
            "partner_id": 101,
            "call_status": "initiated",
        }
        call_repository.update_cdr.return_value = True

        with patch.object(handler, "_relay_to_voiceai", new_callable=AsyncMock) as mock_relay:
            await handler.process_cdr_api_payload({"duration": 10, "status": "answered"}, call_id="req-123")

        mock_relay.assert_not_awaited()

    async def test_webhook_relays_with_expected_fields(self):
        handler, call_repository = _make_handler()
        call_repository.get_cdr_by_call_id_or_uuid.return_value = {
            "_id": "cdr-1",
            "call_id": "req-123",
            "partner_id": 101,
            "did_number": "911234567890",
            "customer": "919876543210",
            "call_status": "initiated",
        }
        call_repository.update_cdr.return_value = True

        payload = {"request_id": "req-123", "leg": "a", "duration": 15, "status": "answered"}

        with patch.object(handler, "_relay_to_voiceai", new_callable=AsyncMock) as mock_relay:
            await handler.process_webhook(payload)

        mock_relay.assert_awaited_once()
        (relay_payload,) = mock_relay.call_args[0]
        assert relay_payload["vendor"] == "piopiy"
        assert relay_payload["call_id"] == "req-123"
        assert relay_payload["partner_id"] == 101
        assert relay_payload["did_number"] == "911234567890"
        assert relay_payload["phone"] == "919876543210"
        assert relay_payload["duration_seconds"] == 15

    async def test_webhook_skips_relay_when_no_partner_id(self):
        handler, call_repository = _make_handler()
        call_repository.get_cdr_by_call_id_or_uuid.return_value = {
            "_id": "cdr-1",
            "call_id": "req-123",
            "call_status": "initiated",
        }
        call_repository.update_cdr.return_value = True

        with patch.object(handler, "_relay_to_voiceai", new_callable=AsyncMock) as mock_relay:
            await handler.process_webhook({"request_id": "req-123"})

        mock_relay.assert_not_awaited()

    async def test_falls_back_to_call_id_when_request_id_absent(self):
        handler, call_repository = _make_handler()
        call_repository.get_cdr_by_call_id_or_uuid.return_value = {
            "_id": "cdr-1",
            "call_id": "call-abc",
            "partner_id": 101,
            "call_status": "initiated",
        }
        call_repository.update_cdr.return_value = True

        result = await handler.process_webhook({"call_id": "call-abc", "duration": 5, "status": "answered"})

        assert result["call_id"] == "call-abc"
        call_repository.get_cdr_by_call_id_or_uuid.assert_awaited_with("call-abc", None)


_PUBLISH_PATH = "src.components.partner_webhook.tasks.deliver_webhook_event"


def _cdr(**over):
    base = {
        "_id": "cdr-1", "call_id": "req-123", "partner_id": 101, "customer": "919876543210",
        "call_status": "initiated", "external_ref": "att-1",
    }
    return {**base, **over}


@pytest.mark.asyncio
class TestPiopiyPartnerWebhook:
    async def test_first_final_delivery_queues_one_signed_event_with_the_attempt_ref(self):
        handler, repo = _make_handler()
        repo.get_cdr_by_call_id_or_uuid.return_value = _cdr()
        repo.update_cdr.return_value = True
        with patch(_PUBLISH_PATH) as deliver:
            await handler.process_webhook({"request_id": "req-123", "leg": "a", "duration": 42, "status": "answered"})
        deliver.apply_async.assert_called_once()
        kwargs = deliver.apply_async.call_args.kwargs["kwargs"]
        assert kwargs["partner_id"] == 101 and kwargs["event_type"] == "call.completed"
        assert kwargs["payload"]["external_ref"] == "att-1"
        assert kwargs["payload"]["talk_time"] == 42

    async def test_missed_call_is_pushed_too(self):
        handler, repo = _make_handler()
        repo.get_cdr_by_call_id_or_uuid.return_value = _cdr()
        repo.update_cdr.return_value = True
        with patch(_PUBLISH_PATH) as deliver:
            await handler.process_webhook({"request_id": "req-123", "leg": "a", "duration": 0})
        deliver.apply_async.assert_called_once()

    async def test_a_later_leg_of_an_already_final_call_sends_nothing(self):
        handler, repo = _make_handler()
        repo.get_cdr_by_call_id_or_uuid.return_value = _cdr(call_status="answered")
        repo.update_cdr.return_value = True
        with patch(_PUBLISH_PATH) as deliver:
            await handler.process_webhook({"request_id": "req-123", "leg": "ai", "recording": {"enabled": True, "file_url": "u"}})
        deliver.apply_async.assert_not_called()

    async def test_no_partner_sends_nothing(self):
        handler, repo = _make_handler()
        repo.get_cdr_by_call_id_or_uuid.return_value = _cdr(partner_id=None)
        repo.update_cdr.return_value = True
        with patch(_PUBLISH_PATH) as deliver:
            await handler.process_webhook({"request_id": "req-123", "leg": "a", "duration": 42, "status": "answered"})
        deliver.apply_async.assert_not_called()

    async def test_a_queueing_failure_never_fails_the_vendor_webhook(self):
        handler, repo = _make_handler()
        repo.get_cdr_by_call_id_or_uuid.return_value = _cdr()
        repo.update_cdr.return_value = True
        with patch(_PUBLISH_PATH) as deliver:
            deliver.apply_async.side_effect = RuntimeError("broker down")
            result = await handler.process_webhook({"request_id": "req-123", "leg": "a", "duration": 42, "status": "answered"})
        assert result["status"] == "success"

    async def test_api_polled_payloads_never_publish(self):
        handler, repo = _make_handler()
        repo.get_cdr_by_call_id_or_uuid.return_value = _cdr()
        repo.update_cdr.return_value = True
        with patch(_PUBLISH_PATH) as deliver:
            await handler.process_cdr_api_payload({"request_id": "req-123", "duration": 42, "status": "answered"}, "req-123")
        deliver.apply_async.assert_not_called()
