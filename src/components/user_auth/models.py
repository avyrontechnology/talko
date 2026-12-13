from src.components.common.types import PartnerId
from src.utils.timestamped_model import TalkoTimestampedModel


class TalkoUserRole:
    SUPERADMIN = "superadmin"
    MAINTAINER = "maintainer"
    VIEWER = "viewer"

    ALL = (SUPERADMIN, MAINTAINER, VIEWER)


class TalkoUserModel(TalkoTimestampedModel):
    email: str
    name: str
    phone: str | None = None
    # PBKDF2-SHA256 PHC-style string ("pbkdf2-sha256$iter$salt$hash").
    # Raw passwords are never stored.
    password_hash: str
    role: str = TalkoUserRole.VIEWER
    # Null only for cross-partner superadmins.
    partner_id: PartnerId | None = None
    is_active: bool = True
    # True only for a user provisioned via console-core delegation (see
    # TalkoUserAuthService.create_user) — this local row is then a mirror,
    # not the source of truth: role/delete/password changes for it must
    # also reach console-core, not just this collection.
    is_console_managed: bool = False

    class CollectionName:
        TALKO_USERS = "talko_users"
