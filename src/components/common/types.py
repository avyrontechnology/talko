"""Shared talko types.

PartnerId is a canonical UUID-string tenant identifier used across models,
repositories, services, DTOs and controllers.

Migration note:
  partner_id was previously `int`. It is now a UUID string. The type accepts
  UUID | str | int on input (legacy int tolerated during the migration window)
  and normalises to a canonical UUID string.
"""

from __future__ import annotations

from typing import Annotated, Union
from uuid import UUID, uuid5, NAMESPACE_URL
from pydantic import BeforeValidator


def _validate_partner_id(value: Union[UUID, str, int, None]) -> str:
    """Normalise partner_id to a canonical UUID string.

    - UUID   -> str(uuid)
    - str    -> validated as a real UUID, returned as-is
    - int    -> legacy value converted deterministically via UUIDv5 (only
                accepted during the migration window; reject after cutover)
    - None   -> error (partner_id is required on owning models)
    """
    if value is None:
        raise ValueError("partner_id is required")
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, bool):
        # bool is a subclass of int — reject explicitly
        raise TypeError("partner_id must be UUID|str, not bool")
    if isinstance(value, int):
        # Legacy int -> deterministic UUID v5 so the mapping is reproducible
        # across staging/prod without syncing a mapping table.
        return str(uuid5(NAMESPACE_URL, str(value)))
    if isinstance(value, str):
        # Validate it is a real UUID
        UUID(value)  # raises ValueError if not a valid UUID
        return value
    raise TypeError(f"partner_id must be UUID|str|int, got {type(value).__name__}")


PartnerId = Annotated[str, BeforeValidator(_validate_partner_id)]

# Placeholder partner UUID used where legacy code used partner_id=0
# (e.g. wholesaler-owned / default DIDs not tied to a real partner).
PLACEHOLDER_PARTNER_ID = str(UUID(int=0))

__all__ = ["PartnerId", "PLACEHOLDER_PARTNER_ID"]
