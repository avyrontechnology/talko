"""Ops helpers: make sure a partner has a webhook config, and hand its signing secret to the engine.

Pure functions over the service/repository so they are testable; `scripts/partner_webhook_secret.py`
wires them to the real database. The secret is returned to the caller, never logged.
"""

from typing import Any

from src.components.partner_webhook.constant import CALL_COMPLETED_EVENT
from src.components.partner_webhook.dto import TalkoContract


async def ensure_config(service: Any, repository: Any, partner_id: Any, url: str) -> str:
    """Create the partner's config, or bring an existing one to this url, active and subscribed.

    Safe to run again: returns `created`, `updated` or `unchanged`.
    """
    existing = await repository.find_config_by_partner_id(partner_id)
    if existing is None:
        await service.create_webhook_config(
            TalkoContract.WebhookConfigCreate(partner_id=partner_id, url=url, subscribed_events=[CALL_COMPLETED_EVENT]),
            None,
        )
        return "created"
    events = list(existing.get("subscribed_events") or [])
    changes: dict[str, Any] = {}
    if existing.get("url") != url:
        changes["url"] = url
    if not existing.get("is_active", True):
        changes["is_active"] = True
    if CALL_COMPLETED_EVENT not in events:
        changes["subscribed_events"] = [*events, CALL_COMPLETED_EVENT]
    if not changes:
        return "unchanged"
    await service.update_webhook_config(partner_id, TalkoContract.WebhookConfigUpdate(**changes))
    return "updated"


async def reveal_secret(repository: Any, cipher: Any, partner_id: Any) -> str | None:
    """The partner's plaintext signing secret, or None when it has no config."""
    config = await repository.find_config_by_partner_id(partner_id)
    if config is None:
        return None
    return cipher.decrypt(config["signing_secret_encrypted"])
