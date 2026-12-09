from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.components.call_management.handlers.webhook_base_handler import TalkoWebhookHandler
from src.core.environment import TalkoENV


class TestWebhookHandler:
    @pytest.mark.asyncio
    async def test_abstract_base_functionality(self):
        """Test basic initialization and hit the 'pass' lines via super()."""

        class MockWebhookHandler(TalkoWebhookHandler):
            async def process_webhook(self, payload):
                await super().process_webhook(payload)
                return {"status": "mocked"}

            async def process_cdr_api_payload(self, payload, call_id=None, uuid=None):
                await super().process_cdr_api_payload(payload, call_id, uuid)
                return {"status": "mocked"}

        mock_logger = MagicMock()
        mock_call_repo = MagicMock()

        handler = MockWebhookHandler(logger=mock_logger, call_repository=mock_call_repo, vendor_type="tata_tele")

        await handler.process_webhook({})
        await handler.process_cdr_api_payload({})

        assert handler.vendor_type == "tata_tele"
        assert handler.datetime_util is not None

    def test_cannot_instantiate_abstract_class(self):
        """
        Ensures the class remains abstract.
        """
        with pytest.raises(TypeError) as excinfo:
            TalkoWebhookHandler(MagicMock(), MagicMock(), "vendor")

        assert "Can't instantiate abstract class TalkoWebhookHandler" in str(excinfo.value)


class TestRelayToVoiceai:
    """_relay_to_voiceai is shared by any vendor handler relaying PSTN CDR
    outcomes to voiceai's generic POST /pstn-cdr webhook (currently only
    TalkoPiopiyWebhookHandler)."""

    _HTTPX_PATCH_PATH = "src.components.call_management.handlers.webhook_base_handler.httpx.AsyncClient"

    def _make_handler(self):
        class MockWebhookHandler(TalkoWebhookHandler):
            async def process_webhook(self, payload):
                return {"status": "mocked"}

            async def process_cdr_api_payload(self, payload, call_id=None, uuid=None):
                return {"status": "mocked"}

        return MockWebhookHandler(logger=MagicMock(), call_repository=MagicMock(), vendor_type="piopiy")

    def _mock_httpx_client(self):
        mock_response = MagicMock()
        mock_response.raise_for_status = MagicMock()
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        return mock_client

    @pytest.mark.asyncio
    async def test_relays_when_url_configured(self):
        handler = self._make_handler()
        payload = {"vendor": "piopiy", "call_id": "req-123", "partner_id": 101}
        mock_client = self._mock_httpx_client()

        with (
            patch.object(TalkoENV, "VOICEAI_PSTN_CDR_WEBHOOK_URL", "https://voiceai.test/pstn-cdr"),
            patch.object(TalkoENV, "CDR_WEBHOOK_RELAY_SECRET", "shh"),
            patch(self._HTTPX_PATCH_PATH, return_value=mock_client),
        ):
            await handler._relay_to_voiceai(payload)

        mock_client.post.assert_awaited_once()
        args, kwargs = mock_client.post.call_args
        assert args[0] == "https://voiceai.test/pstn-cdr"
        assert kwargs["json"] == payload
        assert kwargs["headers"] == {"X-Webhook-Secret": "shh"}

    @pytest.mark.asyncio
    async def test_skips_when_url_not_configured(self):
        handler = self._make_handler()
        mock_client = self._mock_httpx_client()

        with (
            patch.object(TalkoENV, "VOICEAI_PSTN_CDR_WEBHOOK_URL", ""),
            patch(self._HTTPX_PATCH_PATH, return_value=mock_client),
        ):
            await handler._relay_to_voiceai({"call_id": "req-123"})

        mock_client.post.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_relay_failure_is_swallowed(self):
        handler = self._make_handler()
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(side_effect=RuntimeError("boom"))
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)

        with (
            patch.object(TalkoENV, "VOICEAI_PSTN_CDR_WEBHOOK_URL", "https://voiceai.test/pstn-cdr"),
            patch(self._HTTPX_PATCH_PATH, return_value=mock_client),
        ):
            await handler._relay_to_voiceai({"call_id": "req-123"})  # must not raise
