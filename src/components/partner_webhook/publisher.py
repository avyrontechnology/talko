"""Publishes the partner's signed `call.completed` webhook when a call first becomes final.

One place for the payload shape so every vendor handler sends the same body. Delivery is queued
(Celery) and best effort: the CDR write has already succeeded, so a queueing problem never fails
the vendor webhook that triggered it.
"""

from typing import Any
from uuid import uuid4

from src.components.cdr.helper import TalkoCommonCDRHelper
from src.components.partner_webhook.constant import CALL_COMPLETED_EVENT

#: Final statuses the partner is told about. Anything else (initiated, in-progress, ...) is not final.
PUSHED_STATUSES = frozenset({"answered", "missed"})


def publish_call_completed(partner_id: Any, cdr: dict[str, Any], updates: dict[str, Any], logger: Any) -> bool:
    """Queue the webhook when this update made the call final. Returns True when it was queued.

    Only an update that carries a final `call_status` publishes, so later legs of the same call
    (for example a recording-only delivery) never send a second event.
    """
    if not partner_id or updates.get("call_status") not in PUSHED_STATUSES:
        return False
    try:
        # Imported here so importing a vendor handler does not pull in the Celery task module.
        from src.components.partner_webhook.tasks import deliver_webhook_event

        deliver_webhook_event.apply_async(
            kwargs={
                "partner_id": partner_id,
                "event_type": CALL_COMPLETED_EVENT,
                "event_id": str(uuid4()),
                "payload": {
                    **TalkoCommonCDRHelper.create_filtered_cdr({**cdr, **updates}, logger),
                    # Echo the caller's PlaceCall.external_ref (None for non-campaign calls).
                    "external_ref": cdr.get("external_ref"),
                },
            }
        )
    except Exception as exc:  # best effort: never fail the vendor webhook over a queueing problem
        logger.error(f"[PARTNER_WEBHOOK] could not queue call.completed for partner_id={partner_id}: {exc!r}")
        return False
    return True
