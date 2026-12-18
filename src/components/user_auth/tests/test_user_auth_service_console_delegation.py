"""Unit tests for TalkoUserAuthService's console-core delegation (Phase C).

Mocks TalkoRPCServiceFactory.get_optional_service so no real gRPC client or
network is ever touched.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from grpc import StatusCode
from grpc.aio import AioRpcError

from src.components.user_auth.dto import TalkoContract
from src.components.user_auth.services import (
    TalkoInactiveUserError,
    TalkoInvalidCredentialsError,
    TalkoServiceDisabledError,
    TalkoUserAuthService,
    TalkoUserExistsError,
)

PARTNER_ID = "334b6b31-12a2-5bfc-bf4f-870c0954b343"


class FakeRepo:
    def __init__(self):
        self.docs = {}

    async def count_users(self):
        return len(self.docs)

    async def insert_user(self, doc):
        user_id = doc.get("_id") or f"user-{len(self.docs) + 1}"
        self.docs[user_id] = {**doc, "_id": user_id}
        return user_id

    async def find_by_email(self, email):
        lowered = email.strip().lower()
        return next((d for d in self.docs.values() if d["email"] == lowered), None)

    async def find_by_id(self, user_id):
        doc = self.docs.get(user_id)
        return dict(doc) if doc else None

    async def list_users(self, limit=100):
        return list(self.docs.values())[:limit]

    async def update_user(self, user_id, patch):
        if user_id not in self.docs:
            return False
        self.docs[user_id].update(patch)
        return True

    async def delete_user(self, user_id):
        return self.docs.pop(user_id, None) is not None


def make_service(repo=None):
    return TalkoUserAuthService(repository=repo or FakeRepo(), logger=MagicMock())


def _rpc_error(code):
    err = AioRpcError(code, None, None, "boom")
    return err


def _patched_flag(on: bool):
    return patch("src.core.environment.TalkoENV.TALKO_CENTRAL_LOGIN", on)


def _patched_factory(client_by_service: dict):
    return patch(
        "src.grpc_client.rpc_service_factory.TalkoRPCServiceFactory.get_optional_service",
        side_effect=lambda service_name: client_by_service.get(service_name),
    )


def _patched_jwt_secret():
    return patch("src.core.environment.TalkoENV.TALKO_JWT_SECRET", "test-secret")


async def _seed_bootstrap(repo):
    service = make_service(repo)
    with _patched_flag(False):
        await service.signup(TalkoContract.Signup(name="Root", email="root@example.com", password="Str0ng!Pass1"))
    return service


def provision_payload(**overrides):
    data = {
        "name": "Aarav Sharma",
        "email": "aarav@example.com",
        "phone": "+919889560593",
        "password": "Str0ng!Pass1",
        "role": "viewer",
        "partner_id": PARTNER_ID,
    }
    data.update(overrides)
    return TalkoContract.AdminCreateUser(**data)


@pytest.mark.asyncio
class TestCreateUserDelegation:
    async def test_delegates_and_mirrors_locally(self):
        repo = FakeRepo()
        service = await _seed_bootstrap(repo)

        auth_client = AsyncMock()
        auth_client.get_partner_roles = AsyncMock(
            return_value=[{"id": "role-viewer", "hierarchy": 8, "is_active": True}]
        )
        auth_client.create_user = AsyncMock(
            return_value={
                "user_id": "console-user-1",
                "name": "Aarav Sharma",
                "email": "aarav@example.com",
                "partner_id": PARTNER_ID,
                "role_id": "role-viewer",
            }
        )

        with _patched_flag(True), _patched_factory({"auth": auth_client}):
            user = await service.create_user(provision_payload())

        assert user["id"] == "console-user-1"
        assert repo.docs["console-user-1"]["is_console_managed"] is True
        assert repo.docs["console-user-1"]["password_hash"] == ""
        auth_client.create_user.assert_awaited_once()

    async def test_already_exists_maps_to_talko_user_exists(self):
        repo = FakeRepo()
        service = await _seed_bootstrap(repo)

        auth_client = AsyncMock()
        auth_client.get_partner_roles = AsyncMock(
            return_value=[{"id": "role-viewer", "hierarchy": 8, "is_active": True}]
        )
        auth_client.create_user = AsyncMock(side_effect=_rpc_error(StatusCode.ALREADY_EXISTS))

        with _patched_flag(True), _patched_factory({"auth": auth_client}):
            with pytest.raises(TalkoUserExistsError):
                await service.create_user(provision_payload())

    async def test_no_matching_console_role_raises(self):
        repo = FakeRepo()
        service = await _seed_bootstrap(repo)

        auth_client = AsyncMock()
        auth_client.get_partner_roles = AsyncMock(return_value=[])

        with _patched_flag(True), _patched_factory({"auth": auth_client}):
            with pytest.raises(ValueError):
                await service.create_user(provision_payload())
        auth_client.create_user.assert_not_called()

    async def test_stays_local_when_flag_off(self):
        repo = FakeRepo()
        service = await _seed_bootstrap(repo)

        auth_client = AsyncMock()
        with _patched_flag(False), _patched_factory({"auth": auth_client}):
            user = await service.create_user(provision_payload())

        assert repo.docs[user["id"]]["is_console_managed"] is False
        auth_client.create_user.assert_not_called()


@pytest.mark.asyncio
class TestUpdateUserRoleDelegation:
    async def _console_user(self, repo):
        repo.docs["console-user-1"] = {
            "_id": "console-user-1",
            "email": "aarav@example.com",
            "name": "Aarav",
            "phone": None,
            "password_hash": "",
            "role": "viewer",
            "partner_id": PARTNER_ID,
            "is_active": True,
            "is_console_managed": True,
        }

    async def test_delegates_role_change_then_mirrors(self):
        repo = FakeRepo()
        await self._console_user(repo)
        service = make_service(repo)

        auth_client = AsyncMock()
        auth_client.get_partner_roles = AsyncMock(
            return_value=[{"id": "role-maintainer", "hierarchy": 3, "is_active": True}]
        )
        user_client = AsyncMock()
        user_client.update_user_role = AsyncMock(
            return_value={"user_id": "console-user-1", "role_id": "role-maintainer", "message": "ok"}
        )

        with _patched_flag(True), _patched_factory({"auth": auth_client, "user": user_client}):
            updated = await service.update_user(
                "console-user-1",
                TalkoContract.UpdateUser(role="maintainer"),
                acting_user_id="acting-console-id",
            )

        assert updated["role"] == "maintainer"
        user_client.update_user_role.assert_awaited_once_with(
            acting_user_id="acting-console-id", user_id="console-user-1", role_id="role-maintainer"
        )

    async def test_missing_acting_user_id_raises(self):
        repo = FakeRepo()
        await self._console_user(repo)
        service = make_service(repo)

        with _patched_flag(True), _patched_factory({}):
            with pytest.raises(ValueError):
                await service.update_user("console-user-1", TalkoContract.UpdateUser(role="maintainer"))

    async def test_partner_or_active_change_rejected_for_console_managed(self):
        repo = FakeRepo()
        await self._console_user(repo)
        service = make_service(repo)

        with _patched_flag(True), _patched_factory({}):
            with pytest.raises(ValueError):
                await service.update_user(
                    "console-user-1", TalkoContract.UpdateUser(is_active=False), acting_user_id="acting-id"
                )

    async def test_permission_denied_maps_to_value_error(self):
        repo = FakeRepo()
        await self._console_user(repo)
        service = make_service(repo)

        auth_client = AsyncMock()
        auth_client.get_partner_roles = AsyncMock(
            return_value=[{"id": "role-maintainer", "hierarchy": 3, "is_active": True}]
        )
        user_client = AsyncMock()
        user_client.update_user_role = AsyncMock(side_effect=_rpc_error(StatusCode.PERMISSION_DENIED))

        with _patched_flag(True), _patched_factory({"auth": auth_client, "user": user_client}):
            with pytest.raises(ValueError):
                await service.update_user(
                    "console-user-1", TalkoContract.UpdateUser(role="maintainer"), acting_user_id="acting-id"
                )

    async def test_local_only_user_unaffected(self):
        repo = FakeRepo()
        service = await _seed_bootstrap(repo)
        with _patched_flag(False):
            local = await service.create_user(provision_payload())

        user_client = AsyncMock()
        with _patched_flag(True), _patched_factory({"user": user_client}):
            updated = await service.update_user(local["id"], TalkoContract.UpdateUser(role="maintainer"))

        assert updated["role"] == "maintainer"
        user_client.update_user_role.assert_not_called()


@pytest.mark.asyncio
class TestDeleteUserDelegation:
    async def test_delegates_then_deletes_locally(self):
        repo = FakeRepo()
        repo.docs["console-user-1"] = {
            "_id": "console-user-1",
            "email": "aarav@example.com",
            "role": "viewer",
            "partner_id": PARTNER_ID,
            "is_console_managed": True,
        }
        service = make_service(repo)

        user_client = AsyncMock()
        user_client.delete_user = AsyncMock(return_value="User deleted successfully")

        with _patched_flag(True), _patched_factory({"user": user_client}):
            deleted = await service.delete_user("console-user-1", acting_user_id="acting-id")

        assert deleted is True
        assert "console-user-1" not in repo.docs
        user_client.delete_user.assert_awaited_once_with(acting_user_id="acting-id", user_id="console-user-1")

    async def test_not_found_returns_false(self):
        repo = FakeRepo()
        service = make_service(repo)
        with _patched_flag(True), _patched_factory({}):
            assert await service.delete_user("missing", acting_user_id="acting-id") is False

    async def test_console_error_fails_closed_without_local_delete(self):
        repo = FakeRepo()
        repo.docs["console-user-1"] = {
            "_id": "console-user-1",
            "email": "aarav@example.com",
            "role": "viewer",
            "partner_id": PARTNER_ID,
            "is_console_managed": True,
        }
        service = make_service(repo)

        user_client = AsyncMock()
        user_client.delete_user = AsyncMock(side_effect=_rpc_error(StatusCode.NOT_FOUND))

        with _patched_flag(True), _patched_factory({"user": user_client}):
            with pytest.raises(RuntimeError):
                await service.delete_user("console-user-1", acting_user_id="acting-id")

        assert "console-user-1" in repo.docs  # not removed locally on failure

    async def test_local_only_user_deleted_without_console_call(self):
        repo = FakeRepo()
        service = await _seed_bootstrap(repo)
        with _patched_flag(False):
            local = await service.create_user(provision_payload())

        user_client = AsyncMock()
        with _patched_flag(True), _patched_factory({"user": user_client}):
            deleted = await service.delete_user(local["id"])

        assert deleted is True
        user_client.delete_user.assert_not_called()


@pytest.mark.asyncio
class TestChangePasswordDelegation:
    async def test_delegates_for_console_managed_user(self):
        repo = FakeRepo()
        repo.docs["console-user-1"] = {
            "_id": "console-user-1",
            "email": "aarav@example.com",
            "password_hash": "",
            "is_console_managed": True,
        }
        service = make_service(repo)

        auth_client = AsyncMock()
        auth_client.reset_password = AsyncMock(return_value="Password updated successfully")

        with _patched_flag(True), _patched_factory({"auth": auth_client}):
            await service.change_password(
                "console-user-1",
                TalkoContract.ChangePassword(current_password="Old!Pass1", new_password="New!Pass1"),
            )

        auth_client.reset_password.assert_awaited_once_with(
            acting_user_id="console-user-1",
            email="aarav@example.com",
            current_password="Old!Pass1",
            new_password="New!Pass1",
        )

    async def test_wrong_current_password_mapped_to_invalid_credentials(self):
        repo = FakeRepo()
        repo.docs["console-user-1"] = {
            "_id": "console-user-1",
            "email": "aarav@example.com",
            "password_hash": "",
            "is_console_managed": True,
        }
        service = make_service(repo)

        auth_client = AsyncMock()
        auth_client.reset_password = AsyncMock(side_effect=_rpc_error(StatusCode.FAILED_PRECONDITION))

        with _patched_flag(True), _patched_factory({"auth": auth_client}):
            with pytest.raises(TalkoInvalidCredentialsError):
                await service.change_password(
                    "console-user-1",
                    TalkoContract.ChangePassword(current_password="Wrong!Pass1", new_password="New!Pass1"),
                )

    async def test_local_only_user_changes_password_locally(self):
        repo = FakeRepo()
        service = await _seed_bootstrap(repo)
        with _patched_flag(False):
            local = await service.create_user(provision_payload())

        auth_client = AsyncMock()
        with _patched_flag(True), _patched_factory({"auth": auth_client}):
            await service.change_password(
                local["id"],
                TalkoContract.ChangePassword(current_password="Str0ng!Pass1", new_password="New!Pass1"),
            )

        auth_client.reset_password.assert_not_called()
        from src.components.user_auth.passwords import verify_password

        assert verify_password("New!Pass1", repo.docs[local["id"]]["password_hash"]) is True

    async def test_local_only_user_wrong_password_rejected(self):
        repo = FakeRepo()
        service = await _seed_bootstrap(repo)
        with _patched_flag(False):
            local = await service.create_user(provision_payload())

        with _patched_flag(False):
            with pytest.raises(TalkoInvalidCredentialsError):
                await service.change_password(
                    local["id"],
                    TalkoContract.ChangePassword(current_password="Wrong!Pass1", new_password="New!Pass1"),
                )


@pytest.mark.asyncio
class TestLoginDelegation:
    async def test_central_login_success(self):
        repo = FakeRepo()
        service = make_service(repo)

        auth_client = AsyncMock()
        auth_client.talko_login = AsyncMock(
            return_value={
                "user_id": "console-user-1",
                "email": "aarav@example.com",
                "name": "Aarav",
                "is_active": True,
                "is_talko_enabled": True,
                "role_hierarchy": 8,
                "partner_id": PARTNER_ID,
            }
        )

        with _patched_flag(True), _patched_jwt_secret(), _patched_factory({"auth": auth_client}):
            out = await service.login(TalkoContract.Login(credential="aarav@example.com", password="Str0ng!Pass1"))

        assert out["token"]
        assert out["token_type"] == "bearer"
        auth_client.talko_login.assert_awaited_once_with(credential="aarav@example.com", password="Str0ng!Pass1")
        assert repo.docs == {}  # central login never touches the local repo

    async def test_central_login_bad_credentials_no_fallback(self):
        repo = FakeRepo()
        service = await _seed_bootstrap(repo)
        with _patched_flag(False):
            await service.create_user(provision_payload())

        auth_client = AsyncMock()
        auth_client.talko_login = AsyncMock(return_value=None)

        with _patched_flag(True), _patched_jwt_secret(), _patched_factory({"auth": auth_client}):
            with pytest.raises(TalkoInvalidCredentialsError):
                # Correct local password, but console says bad creds — must
                # not silently succeed via a local fallback.
                await service.login(TalkoContract.Login(credential="aarav@example.com", password="Str0ng!Pass1"))

    @pytest.mark.parametrize("flag_fields", [{"is_talko_enabled": False}, {}])
    async def test_central_login_talko_disabled_is_refused_without_fallback(self, flag_fields):
        """Valid credentials + active account but Talko flag off (or absent,
        e.g. an older console-core) must be refused -- fail closed -- and must
        not fall back to the local repo."""
        repo = FakeRepo()
        service = await _seed_bootstrap(repo)
        with _patched_flag(False):
            await service.create_user(provision_payload())

        auth_client = AsyncMock()
        auth_client.talko_login = AsyncMock(
            return_value={
                "user_id": "console-user-1",
                "email": "aarav@example.com",
                "is_active": True,
                "role_hierarchy": 8,
                "partner_id": PARTNER_ID,
                **flag_fields,
            }
        )

        with _patched_flag(True), _patched_jwt_secret(), _patched_factory({"auth": auth_client}):
            with pytest.raises(TalkoServiceDisabledError):
                await service.login(TalkoContract.Login(credential="aarav@example.com", password="Str0ng!Pass1"))

    async def test_service_disabled_is_an_inactive_user_error(self):
        """Controller maps TalkoInactiveUserError to 403; the new error must ride that path."""
        assert issubclass(TalkoServiceDisabledError, TalkoInactiveUserError)

    async def test_central_login_inactive_user_no_fallback(self):
        repo = FakeRepo()
        service = make_service(repo)

        auth_client = AsyncMock()
        auth_client.talko_login = AsyncMock(
            return_value={
                "user_id": "console-user-1",
                "email": "aarav@example.com",
                "is_active": False,
                "role_hierarchy": 8,
                "partner_id": PARTNER_ID,
            }
        )

        with _patched_flag(True), _patched_jwt_secret(), _patched_factory({"auth": auth_client}):
            with pytest.raises(TalkoInactiveUserError):
                await service.login(TalkoContract.Login(credential="aarav@example.com", password="Str0ng!Pass1"))

    async def test_transport_error_falls_back_to_local(self):
        repo = FakeRepo()
        service = await _seed_bootstrap(repo)
        with _patched_flag(False):
            await service.create_user(provision_payload())

        auth_client = AsyncMock()
        auth_client.talko_login = AsyncMock(side_effect=_rpc_error(StatusCode.UNAVAILABLE))

        with _patched_flag(True), _patched_jwt_secret(), _patched_factory({"auth": auth_client}):
            out = await service.login(TalkoContract.Login(credential="aarav@example.com", password="Str0ng!Pass1"))

        assert out["token"]
        auth_client.talko_login.assert_awaited_once()
