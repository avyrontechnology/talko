"""Ops CLI: read-only census of talko_users against console-core's user
directory, by email — talko's equivalent of voiceai's
``backfill_console_partner_ids.py --census`` (Phase D readiness check).

Writes nothing anywhere. Run inside the talko-api container, where the
real Mongo connection and console-core gRPC client are already wired up:

    docker exec <talko-api-container> python3 scripts/census_talko_users.py

Gate: Phase D (full cutover) must not proceed while this reports any
unmatched ACTIVE talko user — treat that count as a release-readiness
metric, same as voiceai's own census.
"""

import asyncio

from src.components.user_auth.repository import TalkoUserRepository
from src.core.doc_db import TalkoDocDatabaseSessionManager
from src.grpc_client.constants import TalkoGrpcServices
from src.grpc_client.rpc_service_factory import TalkoRPCServiceFactory
from src.loggers.talko_service_logger import TalkoServiceLogger


async def build_console_index(auth_client) -> dict:
    """``email -> {partner_id, user_id, role}`` across every console-core partner."""
    index = {}
    partners = await auth_client.list_partners()
    for partner in partners:
        users = await auth_client.get_active_users_by_partner_id(partner["partner_id"])
        for u in users:
            email = (u.get("email") or "").strip().lower()
            if not email:
                continue
            index[email] = {
                "partner_id": partner["partner_id"],
                "user_id": u["user_id"],
                "role": u["role"],
            }
    return index


async def main() -> None:
    logger = TalkoServiceLogger()
    db_manager = TalkoDocDatabaseSessionManager(logger=logger)
    repository = TalkoUserRepository(db_manager=db_manager, logger=logger)

    auth_client = TalkoRPCServiceFactory.get_optional_service(TalkoGrpcServices.AUTH)
    if auth_client is None:
        print("Console gRPC unavailable — cannot build the console-core index.")
        return

    index = await build_console_index(auth_client)
    docs = await repository.list_users(limit=1_000_000)

    matched, unmatched_active, unmatched_disabled = [], [], []
    for doc in docs:
        email = (doc.get("email") or "").strip().lower()
        hit = index.get(email)
        if hit is not None:
            matched.append(email)
            continue
        if doc.get("is_active", True):
            unmatched_active.append(email)
        else:
            unmatched_disabled.append(email)

    print(f"total talko_users: {len(docs)}")
    print(f"matched in console-core: {len(matched)}")
    print(f"unmatched (disabled, informational only): {len(unmatched_disabled)}")
    print(f"unmatched (ACTIVE — blocks Phase D cutover): {len(unmatched_active)}")
    for email in unmatched_active:
        print(f"  - {email}")


if __name__ == "__main__":
    asyncio.run(main())
