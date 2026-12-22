"""Ops CLI: register the engine's outcome webhook for a partner and export the signing secret.

Run inside the talko-api container (real Mongo and master key are wired there):

    python3 scripts/partner_webhook_secret.py ensure <partner_id> <https-url>
    python3 scripts/partner_webhook_secret.py export <partner_id>      # prints `partner_id:secret`

`ensure` is safe to repeat. `export` refuses to print to a terminal: pipe it to the file that
needs the secret, so the value never appears on a screen or in a log.
"""

import asyncio
import sys

from src.components.partner_webhook.crypto import TalkoWebhookSecretCipher
from src.components.partner_webhook.provisioning import ensure_config, reveal_secret
from src.components.partner_webhook.repository import TalkoPartnerWebhookRepository
from src.components.partner_webhook.services import TalkoPartnerWebhookService
from src.components.partner_webhook.validation import TalkoPartnerWebhookValidator
from src.core.doc_db import TalkoDocDatabaseSessionManager
from src.core.environment import TalkoENV
from src.loggers.talko_service_logger import TalkoServiceLogger
from src.utils.datetime_util import TalkoDateTimeUtil

USAGE = "usage: partner_webhook_secret.py ensure <partner_id> <https-url> | export <partner_id>"


async def main(argv: list[str]) -> int:
    if len(argv) < 3 or argv[1] not in {"ensure", "export"}:
        print(USAGE, file=sys.stderr)
        return 2
    command, partner_id = argv[1], argv[2]
    TalkoServiceLogger.get_logger()  # sets up the shared logger; services log through it
    logger = TalkoServiceLogger()
    repository = TalkoPartnerWebhookRepository(db_manager=TalkoDocDatabaseSessionManager(logger=logger), logger=logger)
    cipher = TalkoWebhookSecretCipher(TalkoENV.WEBHOOK_SECRET_MASTER_KEY)
    if command == "ensure":
        if len(argv) != 4:
            print(USAGE, file=sys.stderr)
            return 2
        service = TalkoPartnerWebhookService(
            repository=repository,
            validator=TalkoPartnerWebhookValidator(logger=logger, repository=repository),
            cipher=cipher,
            logger=logger,
            datetime_util=TalkoDateTimeUtil,
        )
        print(f"{partner_id}: {await ensure_config(service, repository, partner_id, argv[3])}")
        return 0
    if sys.stdout.isatty():
        print("refusing to print a secret to a terminal; pipe the output to a file", file=sys.stderr)
        return 3
    secret = await reveal_secret(repository, cipher, partner_id)
    if secret is None:
        print(f"no webhook config for partner {partner_id}", file=sys.stderr)
        return 1
    print(f"{partner_id}:{secret}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(sys.argv)))
