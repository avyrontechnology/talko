from pydantic import Field

from src.components.common.types import PartnerId
from src.utils.timestamped_model import TalkoTimestampedModel


class TalkoPartnerWebhookConfigModel(TalkoTimestampedModel):
    partner_id: PartnerId
    url: str
    is_active: bool = True
    signing_secret_encrypted: str  # Fernet ciphertext — read back at delivery time to sign
    subscribed_events: list[str] = Field(default_factory=lambda: ["call.completed"])
    created_by_user_id: int | None = None

    class CollectionName:
        PARTNER_WEBHOOK_CONFIGS = "partner_webhook_configs"


class TalkoWebhookDeliveryAttemptModel(TalkoTimestampedModel):
    partner_id: PartnerId
    event_type: str
    event_id: str  # uuid4, stable across retries of the same logical event
    url: str
    attempt_number: int
    status_code: int | None = None
    success: bool = False
    error: str | None = None
    duration_ms: int | None = None

    class CollectionName:
        WEBHOOK_DELIVERY_ATTEMPTS = "webhook_delivery_attempts"
