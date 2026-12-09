from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.components.call_management.piopiy.call_service import (
    PIOPIY_MAX_DURATION_GRACE_SEC,
    TalkoPiopiyCallHandler,
    resolve_max_duration_sec,
)
from src.core.environment import TalkoENV


@pytest.mark.asyncio
class TestPiopiyCallHandler:
    @pytest.fixture
    def handler(self):
        mock_logger = MagicMock()
        config = {
            "generic_url_handler": {
                "call_api": {
                    "api_url": "https://rest.piopiy.com/v3",
                    "auth_credentials": {"token": "fake-token"},
                }
            }
        }
        return TalkoPiopiyCallHandler(config=config, logger=mock_logger, vendor_type="piopiy")

    async def test_make_call_success(self, handler):
        response_data = {"request": "req-abc-123", "message": "call_queued"}

        with (
            patch.object(TalkoENV, "TALKO_PUBLIC_BASE_URL", "https://talko.test"),
            patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post,
        ):
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json = MagicMock(return_value=response_data)
            mock_post.return_value = mock_response

            result = await handler.make_call(
                to_number="+919876543210",
                from_number="+911234567890",
                call_url=None,
                agent_number=None,
                vendor_agent_id="agent-xyz",
            )

        assert result["status"] == "initiated"
        assert result["call_id"] == "req-abc-123"
        assert result["request_id"] == "req-abc-123"
        args, kwargs = mock_post.call_args
        assert args[0] == "https://rest.piopiy.com/v3/voice/agent/call"
        assert kwargs["json"]["agent_id"] == "agent-xyz"
        assert kwargs["json"]["caller_id"] == "911234567890"
        assert kwargs["json"]["to_number"] == "919876543210"
        assert kwargs["json"]["cdr_url"].startswith("https://talko.test")
        assert kwargs["json"]["event_url"].startswith("https://talko.test")
        assert kwargs["headers"]["Authorization"] == "Bearer fake-token"

    async def test_make_call_without_public_base_url_omits_urls(self, handler):
        response_data = {"request": "req-1", "message": "call_queued"}

        with (
            patch.object(TalkoENV, "TALKO_PUBLIC_BASE_URL", ""),
            patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post,
        ):
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json = MagicMock(return_value=response_data)
            mock_post.return_value = mock_response

            await handler.make_call(
                to_number="9876543210",
                from_number="1234567890",
                call_url=None,
                agent_number=None,
                vendor_agent_id="agent-xyz",
            )

        _, kwargs = mock_post.call_args
        assert "cdr_url" not in kwargs["json"]
        assert "event_url" not in kwargs["json"]

    async def test_make_call_missing_vendor_agent_id(self, handler):
        with pytest.raises(ValueError, match="vendor_agent_id"):
            await handler.make_call(
                to_number="9876543210",
                from_number="1234567890",
                call_url=None,
                agent_number=None,
                vendor_agent_id=None,
            )

    async def test_make_call_invalid_to_number(self, handler):
        with pytest.raises(ValueError, match="to_number"):
            await handler.make_call(
                to_number="abc",
                from_number="1234567890",
                call_url=None,
                agent_number=None,
                vendor_agent_id="agent-xyz",
            )

    async def test_make_call_rejected_by_vendor(self, handler):
        with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
            mock_response = MagicMock()
            mock_response.status_code = 400
            mock_response.json = MagicMock(return_value={"message": "bad agent"})
            mock_post.return_value = mock_response

            with pytest.raises(ValueError, match="bad agent"):
                await handler.make_call(
                    to_number="9876543210",
                    from_number="1234567890",
                    call_url=None,
                    agent_number=None,
                    vendor_agent_id="agent-xyz",
                )

    async def test_make_call_missing_request_id_in_response(self, handler):
        with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json = MagicMock(return_value={"message": "ok"})
            mock_post.return_value = mock_response

            with pytest.raises(ValueError, match="no request id"):
                await handler.make_call(
                    to_number="9876543210",
                    from_number="1234567890",
                    call_url=None,
                    agent_number=None,
                    vendor_agent_id="agent-xyz",
                )

    async def test_hangup_call_success(self, handler):
        with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json = MagicMock(return_value={"request_id": "req-2"})
            mock_post.return_value = mock_response

            result = await handler.hangup_call("call-123")

        assert result == {"success": True, "call_id": "call-123", "request_id": "req-2"}
        args, _ = mock_post.call_args
        assert args[0] == "https://rest.piopiy.com/v3/calls/call-123/actions/hangup"

    async def test_hangup_call_requires_call_id(self, handler):
        with pytest.raises(ValueError, match="call_id"):
            await handler.hangup_call("")

    async def test_transfer_call_success(self, handler):
        with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json = MagicMock(return_value={})
            mock_post.return_value = mock_response

            result = await handler.transfer_call("call-123", "9998887776")

        assert result["success"] is True
        _, kwargs = mock_post.call_args
        assert kwargs["json"] == {"to_number": "9998887776"}

    async def test_transfer_call_requires_destination(self, handler):
        with pytest.raises(ValueError, match="destination_number"):
            await handler.transfer_call("call-123", "")

    async def test_action_rejected_by_vendor(self, handler):
        with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
            mock_response = MagicMock()
            mock_response.status_code = 404
            mock_response.json = MagicMock(return_value={"message": "call not found"})
            mock_post.return_value = mock_response

            with pytest.raises(ValueError, match="call not found"):
                await handler.hangup_call("call-does-not-exist")

    def test_missing_auth_token_raises(self):
        handler = TalkoPiopiyCallHandler(
            config={"generic_url_handler": {"call_api": {}}}, logger=MagicMock(), vendor_type="piopiy"
        )
        with pytest.raises(ValueError, match="auth token"):
            handler._headers()


class TestResolveMaxDurationSec:
    def test_uses_default_when_no_context_data(self):
        with patch.object(TalkoENV, "PIOPIY_MAX_DURATION_SEC", 600):
            assert resolve_max_duration_sec(None) == 600
            assert resolve_max_duration_sec({}) == 600

    def test_uses_campaign_limit_plus_grace(self):
        assert resolve_max_duration_sec({"max_call_duration_seconds": 120}) == 120 + PIOPIY_MAX_DURATION_GRACE_SEC

    def test_invalid_limit_falls_back_to_default(self):
        with patch.object(TalkoENV, "PIOPIY_MAX_DURATION_SEC", 600):
            assert resolve_max_duration_sec({"max_call_duration_seconds": "not-a-number"}) == 600
            assert resolve_max_duration_sec({"max_call_duration_seconds": -5}) == 600
