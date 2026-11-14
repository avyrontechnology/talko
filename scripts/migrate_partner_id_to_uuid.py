"""One-time MongoDB backfill: convert partner_id from int -> UUID string.

WHAT IT DOES
  1. Discovers every distinct int partner_id value in each target collection.
  2. Maps each int to a deterministic UUID v5 (uuid5(NAMESPACE_URL, str(int))).
  3. update_many() rewrites every doc carrying the int to the UUID string.
  4. Persists the int->UUID mapping to a JSON file for rollback.

WHY UUID v5
  Reproducible across staging/prod without syncing a mapping table — the same
  int always yields the same UUID.

USAGE
  python3 scripts/migrate_partner_id_to_uuid.py --dry-run
  python3 scripts/migrate_partner_id_to_uuid.py --apply

COLLECTIONS
  Edit COLLECTIONS below to match your deployment. Each entry is
  (collection_name, field_name).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from uuid import UUID, uuid5, NAMESPACE_URL

sys.path.insert(0, "src")

from src.core.doc_db import TalkoDocDatabaseSessionManager
from src.core.environment import TalkoENV
from src.loggers.talko_service_logger import TalkoServiceLogger

logger = TalkoServiceLogger.get_logger()

# Deterministic namespace — PIN THIS FOREVER. Changing it breaks rollback.
UUID_NAMESPACE = NAMESPACE_URL

# (collection_name, field_name) — every Mongo collection that stores partner_id.
COLLECTIONS: list[tuple[str, str]] = [
    ("cdr", "partner_id"),
    ("call_record", "partner_id"),
    ("billing_ledger", "partner_id"),
    ("billing_transaction", "partner_id"),
    ("partner_api_keys", "partner_id"),
    ("agent_did_mapping", "partner_id"),
    ("agent_workspace_mapping", "partner_id"),
    ("phone_number", "partner_id"),
    ("did_history", "partner_id"),
    ("assets", "partner_id"),
    ("custom_field_definitions", "partner_id"),
    ("partner_config", "partner_id"),
    ("partner_webhook_configs", "partner_id"),
    ("webhook_delivery_attempts", "partner_id"),
    ("talko_users", "partner_id"),
    ("client", "partner_id"),
]


def int_to_partner_uuid(legacy_int: int) -> str:
    """Deterministic UUID v5 from a legacy int partner id."""
    return str(uuid5(UUID_NAMESPACE, str(legacy_int)))


async def migrate(dry_run: bool = True) -> None:
    env = TalkoENV()
    manager = TalkoDocDatabaseSessionManager(logger=logger)

    total_converted = 0
    mapping: dict[int, str] = {}

    try:
        manager._initialize_client()
        db = manager._db

        for coll_name, field in COLLECTIONS:
            collection = db[coll_name]

            # Find distinct legacy int values present in this collection.
            pipeline = [
                {"$match": {field: {"$type": "int"}}},
                {"$group": {"_id": f"${field}"}},
            ]
            distinct_ints = [
                doc["_id"]
                async for doc in collection.aggregate(pipeline)
                if isinstance(doc.get("_id"), int)
            ]

            if not distinct_ints:
                logger.info(f"{coll_name}: no int partner_id values — skipping")
                continue

            logger.info(
                f"{coll_name}: {len(distinct_ints)} distinct int partner_id values"
            )

            for legacy_int in sorted(distinct_ints):
                new_uuid = int_to_partner_uuid(legacy_int)
                mapping[legacy_int] = new_uuid

                if dry_run:
                    n = await collection.count_documents({field: legacy_int})
                    logger.info(
                        f"  [DRY-RUN] {coll_name}: partner_id={legacy_int} -> {new_uuid} ({n} docs)"
                    )
                else:
                    result = await collection.update_many(
                        {field: legacy_int},
                        {"$set": {field: new_uuid}},
                    )
                    total_converted += result.modified_count
                    logger.info(
                        f"  {coll_name}: partner_id={legacy_int} -> {new_uuid} "
                        f"({result.modified_count} docs)"
                    )

        if dry_run:
            logger.info("DRY-RUN complete — no changes made. Re-run with --apply to migrate.")
        else:
            logger.info(f"Migration complete. Total documents converted: {total_converted}")

            # Persist mapping for rollback.
            out_path = "/tmp/opencode/partner_id_int_to_uuid_mapping.json"
            with open(out_path, "w") as f:
                json.dump({str(k): v for k, v in mapping.items()}, f, indent=2)
            logger.info(f"Int->UUID mapping written to {out_path}")

    finally:
        await manager.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Migrate partner_id from int to UUID string in MongoDB")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=True,
        help="Report what would change without writing (default)",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Actually perform the migration (overrides --dry-run)",
    )
    args = parser.parse_args()

    dry_run = args.dry_run and not args.apply
    asyncio.run(migrate(dry_run=dry_run))
