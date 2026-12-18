import grpc
from grpc.aio import AioRpcError

from src.components.user_auth.dto import TalkoContract
from src.components.user_auth.models import TalkoUserModel, TalkoUserRole
from src.components.user_auth.passwords import (
    hash_password,
    mint_talko_token,
    verify_password,
)
from src.components.user_auth.repository import TalkoUserRepository
from src.core.environment import TalkoENV
from src.loggers.talko_service_logger import TalkoServiceLogger


class TalkoUserExistsError(ValueError):
    pass


class TalkoInvalidCredentialsError(ValueError):
    pass


class TalkoInactiveUserError(ValueError):
    pass


class TalkoServiceDisabledError(TalkoInactiveUserError):
    """Credentials are valid but Talko is not enabled for the user and/or partner."""


def _public_user(doc: dict) -> dict:
    return {
        "id": str(doc.get("_id")),
        "email": doc.get("email"),
        "name": doc.get("name"),
        "phone": doc.get("phone"),
        "role": doc.get("role", TalkoUserRole.VIEWER),
        "partner_id": doc.get("partner_id"),
        "is_active": bool(doc.get("is_active", True)),
    }


class TalkoUserAuthService:
    """Talko-native accounts: signup, login (Talko JWT), admin user mgmt."""

    def __init__(self, repository: TalkoUserRepository, logger: TalkoServiceLogger):
        self.__repository = repository
        self.__logger = logger

    async def signup(self, payload: TalkoContract.Signup) -> dict:
        """Create a user. The first user ever becomes superadmin (bootstrap).

        Later public signups become INACTIVE viewers with no scope — a
        superadmin activates them with a role + partner (Users table).
        Nothing is asked beyond identity + password at signup.
        """
        existing = await self.__repository.find_by_email(payload.email)
        if existing:
            raise TalkoUserExistsError("Email already registered")
        total = await self.__repository.count_users()
        if total == 0:
            role = TalkoUserRole.SUPERADMIN
            partner_id = None
            is_active = True
        else:
            role = TalkoUserRole.VIEWER
            partner_id = None
            is_active = False
        doc = TalkoUserModel(
            email=payload.email,
            name=payload.name.strip(),
            phone=(payload.phone or "").strip() or None,
            password_hash=hash_password(payload.password),
            role=role,
            partner_id=partner_id,
            is_active=is_active,
        ).model_dump()
        user_id = await self.__repository.insert_user(doc)
        doc["_id"] = user_id
        self.__logger.info(f"Talko user signed up email={payload.email} role={role} active={is_active}")
        return _public_user(doc)

    async def create_user(self, payload: TalkoContract.AdminCreateUser) -> dict:
        """Superadmin-provisioned account with explicit role/scope.

        First user ever still bootstraps to superadmin; otherwise the given
        role/scope apply (non-superadmin roles require a partner_id).

        When ``TALKO_CENTRAL_LOGIN`` is set and this isn't the bootstrap
        user, delegates to console-core's ``CreateUser`` RPC — console-core
        becomes that user's identity of record. A local mirror row is still
        saved (keyed by console-core's own user_id, `password_hash=""`
        since auth is console-core's job from here) so `list_users` /
        `update_user` keep working without a new console-core listing RPC.
        Fails closed on a console-core error (a write): no local fallback.
        """
        existing = await self.__repository.find_by_email(payload.email)
        if existing:
            raise TalkoUserExistsError("Email already registered")
        total = await self.__repository.count_users()
        if total == 0:
            role = TalkoUserRole.SUPERADMIN
            partner_id = payload.partner_id
        else:
            role = payload.role
            partner_id = payload.partner_id
            if role != TalkoUserRole.SUPERADMIN and partner_id is None:
                raise ValueError("Non-superadmin users require a partner_id")

        if total != 0 and partner_id is not None and TalkoENV.TALKO_CENTRAL_LOGIN:
            return await self.__create_user_via_console(payload, role, partner_id)

        doc = TalkoUserModel(
            email=payload.email,
            name=payload.name.strip(),
            phone=(payload.phone or "").strip() or None,
            password_hash=hash_password(payload.password),
            role=role,
            partner_id=partner_id,
            is_active=True,
        ).model_dump()
        user_id = await self.__repository.insert_user(doc)
        doc["_id"] = user_id
        self.__logger.info(f"Talko user provisioned email={payload.email} role={role} partner_id={partner_id}")
        return _public_user(doc)

    async def __create_user_via_console(
        self, payload: TalkoContract.AdminCreateUser, role: str, partner_id: str
    ) -> dict:
        from src.grpc_client.constants import TalkoGrpcServices
        from src.grpc_client.rpc_service_factory import TalkoRPCServiceFactory

        client = TalkoRPCServiceFactory.get_optional_service(TalkoGrpcServices.AUTH)
        if client is None:
            raise RuntimeError("Console gRPC unavailable for user provisioning")
        try:
            role_id = await self.__resolve_console_role_id(partner_id, role, client)
            result = await client.create_user(
                name=payload.name.strip(),
                email=payload.email,
                password=payload.password,
                partner_id=partner_id,
                phone_number=(payload.phone or "").strip(),
                role_id=role_id,
            )
        except AioRpcError as exc:
            self.__logger.error(f"Console-core CreateUser failed for {payload.email}: {exc}")
            if exc.code() == grpc.StatusCode.ALREADY_EXISTS:
                raise TalkoUserExistsError("Email already registered") from exc
            raise RuntimeError("Could not create user in console-core") from exc

        doc = TalkoUserModel(
            email=result["email"],
            name=payload.name.strip(),
            phone=(payload.phone or "").strip() or None,
            password_hash="",  # No local password — auth via console-core.
            role=role,
            partner_id=result["partner_id"],
            is_active=True,
            is_console_managed=True,
        ).model_dump()
        doc["_id"] = result["user_id"]
        await self.__repository.insert_user(doc)
        self.__logger.info(f"Talko user provisioned via console-core email={payload.email} role={role}")
        return _public_user(doc)

    async def __resolve_console_role_id(self, partner_id: str, role: str, client) -> str:
        """Best-effort bridge from Talko's 3-tier role to the partner's real
        console-core role catalog, by reusing `__console_hierarchy_to_role`'s
        existing hierarchy bands. Picks the most-senior matching active role;
        raises rather than guessing if the partner's catalog has none."""
        roles = await client.get_partner_roles(partner_id)
        candidates = [
            r for r in roles if r.get("is_active") and self.__console_hierarchy_to_role(r["hierarchy"]) == role
        ]
        if not candidates:
            raise ValueError(f"Partner {partner_id}'s console role catalog has no role matching '{role}'")
        return min(candidates, key=lambda r: r["hierarchy"])["id"]

    async def login(self, payload: TalkoContract.Login) -> dict:
        """Verify credentials and mint a Talko JWT. Never reveals which half failed."""
        if not TalkoENV.TALKO_JWT_SECRET:
            raise RuntimeError("TALKO_JWT_SECRET is not provisioned")
        if TalkoENV.TALKO_CENTRAL_LOGIN:
            try:
                central = await self.__central_login(payload)
                if central is not None:
                    return central
            except (TalkoInvalidCredentialsError, TalkoInactiveUserError):  # incl. TalkoServiceDisabledError
                raise
            except Exception as exc:
                # Transport/RPC failure: fall back to local validation
                # during migration (dual-run). Remove after cutover.
                self.__logger.warning(
                    "Central login unavailable, falling back to local: {}".format(exc)
                )
        doc = await self.__repository.find_by_email(payload.credential)
        if doc is None or not verify_password(payload.password, doc.get("password_hash") or ""):
            raise TalkoInvalidCredentialsError("Invalid email or password")
        if not doc.get("is_active", True):
            raise TalkoInactiveUserError("Account is disabled")
        token = mint_talko_token(
            secret=TalkoENV.TALKO_JWT_SECRET,
            user_id=str(doc.get("_id")),
            email=doc.get("email"),
            role=doc.get("role", TalkoUserRole.VIEWER),
            partner_id=doc.get("partner_id"),
            ttl_hours=TalkoENV.TALKO_JWT_TTL_HOURS,
        )
        self.__logger.info("Talko user logged in email={}".format(doc.get("email")))
        return {"token": token, "token_type": "bearer"}

    async def __central_login(self, payload: TalkoContract.Login) -> dict | None:
        """Login via console-core. Returns token dict, None on bad creds.

        Transport errors propagate (caller falls back to local validation).
        """
        from src.grpc_client.rpc_service_factory import (
            TalkoGrpcServices,
            TalkoRPCServiceFactory,
        )

        client = TalkoRPCServiceFactory.get_optional_service(TalkoGrpcServices.AUTH)
        if client is None:
            raise RuntimeError("Console gRPC unavailable for central login")
        profile = await client.talko_login(
            credential=payload.credential, password=payload.password
        )
        if profile is None:
            raise TalkoInvalidCredentialsError("Invalid email or password")
        if not profile.get("is_active", False):
            raise TalkoInactiveUserError("Account is disabled")
        # Fail closed: the flag is the user-level AND partner-level toggle
        # resolved by console-core; a missing key is treated as "off".
        if not profile.get("is_talko_enabled", False):
            self.__logger.info(
                "Talko login refused: service disabled email={}".format(payload.credential)
            )
            raise TalkoServiceDisabledError("Talko is not enabled for this account")
        role = self.__console_hierarchy_to_role(profile.get("role_hierarchy", -1))
        token = mint_talko_token(
            secret=TalkoENV.TALKO_JWT_SECRET,
            user_id=profile["user_id"],
            email=profile.get("email", ""),
            role=role,
            partner_id=profile.get("partner_id"),
            ttl_hours=TalkoENV.TALKO_JWT_TTL_HOURS,
        )
        self.__logger.info(
            "Talko user logged in via console email={}".format(payload.credential)
        )
        return {"token": token, "token_type": "bearer"}

    @staticmethod
    def __console_hierarchy_to_role(hierarchy: int) -> TalkoUserRole:
        # Console hierarchy (0 super-admin, lower = senior) to Talko roles.
        try:
            h = int(hierarchy)
        except (TypeError, ValueError):
            h = 99
        if h <= 0:
            return TalkoUserRole.SUPERADMIN
        if h <= 3:
            return TalkoUserRole.MAINTAINER
        return TalkoUserRole.VIEWER

    async def list_users(self, limit: int = 100) -> list[dict]:
        docs = await self.__repository.list_users(limit=min(max(limit, 1), 500))
        return [_public_user(doc) for doc in docs]

    async def update_user(
        self, target_user_id: str, patch: TalkoContract.UpdateUser, acting_user_id: str | None = None
    ) -> dict | None:
        """Superadmin role/partner/active management. Returns updated user or None.

        For a console-managed target (see `create_user`), a role change
        delegates to console-core's ``UpdateUserRole`` RPC first — fails
        closed on a console-core error, no local fallback — then mirrors
        the new role locally too, for `list_users`/this call's own return
        value. A partner/active change on a console-managed target is
        rejected outright: those aren't exposed over the RPCs Phase A
        built (role-only), and a local-only toggle for them would be
        silently ineffective — `login()`'s console path reads is_active
        from console-core, never from here.

        `acting_user_id` is the console-core identity of the caller
        performing the change, required only when delegating.
        """
        doc = await self.__repository.find_by_id(target_user_id)
        if doc is None:
            return None
        fields_set = patch.model_fields_set
        role = patch.role if "role" in fields_set else doc.get("role")
        partner_id = patch.partner_id if "partner_id" in fields_set else doc.get("partner_id")
        if role != TalkoUserRole.SUPERADMIN and partner_id is None:
            raise ValueError("Non-superadmin users require a partner_id")

        if doc.get("is_console_managed"):
            if ("partner_id" in fields_set and patch.partner_id != doc.get("partner_id")) or "is_active" in fields_set:
                raise ValueError(
                    "This user's partner/active state is managed in console-core; change it there instead"
                )
            if "role" in fields_set and role != doc.get("role"):
                await self.__update_role_via_console(target_user_id, role, partner_id, acting_user_id)

        update: dict = {}
        if "role" in fields_set:
            update["role"] = role
        if "partner_id" in fields_set:
            update["partner_id"] = partner_id
        if "is_active" in fields_set:
            update["is_active"] = patch.is_active
        if update:
            await self.__repository.update_user(target_user_id, update)
            doc = await self.__repository.find_by_id(target_user_id)
        return _public_user(doc) if doc else None

    async def __update_role_via_console(
        self, target_user_id: str, role: str, partner_id: str, acting_user_id: str | None
    ) -> None:
        if not acting_user_id:
            raise ValueError("Changing a console-managed user's role requires an acting console identity")
        from src.grpc_client.constants import TalkoGrpcServices
        from src.grpc_client.rpc_service_factory import TalkoRPCServiceFactory

        auth_client = TalkoRPCServiceFactory.get_optional_service(TalkoGrpcServices.AUTH)
        user_client = TalkoRPCServiceFactory.get_optional_service(TalkoGrpcServices.USER)
        if auth_client is None or user_client is None:
            raise RuntimeError("Console gRPC unavailable for role update")
        try:
            role_id = await self.__resolve_console_role_id(partner_id, role, auth_client)
            await user_client.update_user_role(
                acting_user_id=acting_user_id, user_id=target_user_id, role_id=role_id
            )
        except AioRpcError as exc:
            self.__logger.error(f"Console-core UpdateUserRole failed for user {target_user_id}: {exc}")
            if exc.code() in (grpc.StatusCode.PERMISSION_DENIED, grpc.StatusCode.UNAUTHENTICATED):
                raise ValueError("Not permitted to update this user's role in console-core") from exc
            raise RuntimeError("Could not update role in console-core") from exc

    async def delete_user(self, target_user_id: str, acting_user_id: str | None = None) -> bool:
        """Delete a user (superadmin-only; net-new, talko had no delete before).

        For a console-managed target, delegates to console-core's
        ``DeleteUser`` RPC first (a soft-delete there) — fails closed, no
        local fallback — then removes the local mirror row. A local-only
        target is just deleted locally; console-core is never involved.
        """
        doc = await self.__repository.find_by_id(target_user_id)
        if doc is None:
            return False
        if doc.get("is_console_managed"):
            if not acting_user_id:
                raise ValueError("Deleting a console-managed user requires an acting console identity")
            from src.grpc_client.constants import TalkoGrpcServices
            from src.grpc_client.rpc_service_factory import TalkoRPCServiceFactory

            client = TalkoRPCServiceFactory.get_optional_service(TalkoGrpcServices.USER)
            if client is None:
                raise RuntimeError("Console gRPC unavailable for user deletion")
            try:
                await client.delete_user(acting_user_id=acting_user_id, user_id=target_user_id)
            except AioRpcError as exc:
                self.__logger.error(f"Console-core DeleteUser failed for user {target_user_id}: {exc}")
                if exc.code() in (grpc.StatusCode.PERMISSION_DENIED, grpc.StatusCode.UNAUTHENTICATED):
                    raise ValueError("Not permitted to delete this user in console-core") from exc
                raise RuntimeError("Could not delete user in console-core") from exc
        deleted = await self.__repository.delete_user(target_user_id)
        self.__logger.info(f"Talko user deleted user_id={target_user_id}")
        return deleted

    async def change_password(self, user_id: str, payload: TalkoContract.ChangePassword) -> None:
        """Self-service password change (net-new, talko had no change/reset before).

        For a console-managed user, delegates to console-core's
        ``ResetPassword`` RPC, which validates `current_password` itself
        server-side — fails closed. A local-only user is verified and
        updated here directly.

        Raises:
            TalkoInvalidCredentialsError: Wrong current_password (local-only
                user), or AuthNotFoundError-shaped rejection from console.
        """
        doc = await self.__repository.find_by_id(user_id)
        if doc is None:
            raise TalkoInvalidCredentialsError("User not found")

        if doc.get("is_console_managed"):
            from src.grpc_client.constants import TalkoGrpcServices
            from src.grpc_client.rpc_service_factory import TalkoRPCServiceFactory

            client = TalkoRPCServiceFactory.get_optional_service(TalkoGrpcServices.AUTH)
            if client is None:
                raise RuntimeError("Console gRPC unavailable for password change")
            try:
                await client.reset_password(
                    acting_user_id=user_id,
                    email=doc["email"],
                    current_password=payload.current_password,
                    new_password=payload.new_password,
                )
            except AioRpcError as exc:
                self.__logger.error(f"Console-core ResetPassword failed for user {user_id}: {exc}")
                if exc.code() in (grpc.StatusCode.FAILED_PRECONDITION, grpc.StatusCode.PERMISSION_DENIED):
                    raise TalkoInvalidCredentialsError("Current password is incorrect") from exc
                raise RuntimeError("Could not change password in console-core") from exc
            self.__logger.info(f"Talko user changed password via console-core user_id={user_id}")
            return

        if not verify_password(payload.current_password, doc.get("password_hash") or ""):
            raise TalkoInvalidCredentialsError("Current password is incorrect")
        await self.__repository.update_user(user_id, {"password_hash": hash_password(payload.new_password)})
        self.__logger.info(f"Talko user changed password locally user_id={user_id}")
