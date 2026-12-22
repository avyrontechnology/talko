from unittest.mock import AsyncMock, MagicMock

import pytest

from src.components.partner_webhook.provisioning import ensure_config, reveal_secret

PID = "8c1f3f1e-6f0e-4c6e-9d7a-2b5f7a1d3c42"
URL = "https://engine.example/api/v1/campaigns/outcomes"


def _parts(existing=None):
    repo, service = AsyncMock(), AsyncMock()
    repo.find_config_by_partner_id.return_value = existing
    return repo, service


@pytest.mark.asyncio
class TestEnsureConfig:
    async def test_creates_when_missing_subscribed_to_call_completed(self):
        repo, service = _parts()
        assert await ensure_config(service, repo, PID, URL) == "created"
        data = service.create_webhook_config.call_args.args[0]
        assert str(data.partner_id) == PID and data.url == URL and data.subscribed_events == ["call.completed"]

    async def test_second_run_changes_nothing(self):
        repo, service = _parts({"url": URL, "is_active": True, "subscribed_events": ["call.completed"]})
        assert await ensure_config(service, repo, PID, URL) == "unchanged"
        service.create_webhook_config.assert_not_awaited()
        service.update_webhook_config.assert_not_awaited()

    async def test_repoints_reactivates_and_resubscribes_an_existing_config(self):
        repo, service = _parts({"url": "https://old.example/x", "is_active": False, "subscribed_events": ["other"]})
        assert await ensure_config(service, repo, PID, URL) == "updated"
        update = service.update_webhook_config.call_args.args[1]
        assert update.url == URL and update.is_active is True
        assert update.subscribed_events == ["other", "call.completed"]


@pytest.mark.asyncio
class TestRevealSecret:
    async def test_decrypts_the_stored_secret(self):
        repo, _ = _parts({"signing_secret_encrypted": "enc"})
        cipher = MagicMock()
        cipher.decrypt.return_value = "plain"
        assert await reveal_secret(repo, cipher, PID) == "plain"
        cipher.decrypt.assert_called_once_with("enc")

    async def test_none_when_the_partner_has_no_config(self):
        repo, _ = _parts(None)
        assert await reveal_secret(repo, MagicMock(), PID) is None
