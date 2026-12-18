from typing import Any

import grpc
from grpc.aio import AioRpcError

from src.components.common.responses import TalkoInternalServerErrorResponse
from src.grpc_client.console_ids import console_id_list, console_id_str
from src.grpc_client.grpc_client import TalkoGRPCClient
from src.loggers.talko_service_logger import TalkoServiceLogger
from src.pub import auth_pb2, auth_pb2_grpc

logger = TalkoServiceLogger.get_logger()


class TalkoAuthServiceClient(TalkoGRPCClient):
    def __init__(self):
        super().__init__()
        self.stub = auth_pb2_grpc.AuthServiceStub(self.channel)

    @TalkoGRPCClient.call_with_retry
    async def validate_token(self, token, correlation_id="12345"):
        logger.info(f"Sending ValidateToken request for token: {token} correlation_id: {correlation_id}")

        # Create the nested request with MContext and MBody
        mcontext = auth_pb2.MContext(correlation_id=correlation_id)
        mbody = auth_pb2.MBody(token=token)
        request = auth_pb2.ValidateTokenRequest(mcontext=mcontext, mbody=mbody)
        try:
            response = await self.stub.ValidateToken(request)
            logger.info(f"Received response for user: {response.is_active}")
            if not response.is_active:
                return None
            return {
                "is_active": response.is_active,
                "user_session_id": response.session_id,
                "user_id": response.user_id,
                "partner_id": response.partner_id,
            }
        except AioRpcError as exc:
            logger.error(f"gRPC error during ValidateToken: {exc}")
            if exc.code() == grpc.StatusCode.UNAVAILABLE:
                return TalkoInternalServerErrorResponse(detail="Authentication service unavailable")
            raise

    @TalkoGRPCClient.call_with_retry
    async def talko_login(self, credential, password):
        """Centralized login: console verifies credentials, returns profile.

        Returns profile dict on success, None on bad credentials.
        Raises on transport errors (caller decides fallback).
        """
        logger.info(f"Sending TalkoLogin request for credential: {credential}")
        request = auth_pb2.TalkoLoginRequest(credential=credential, password=password)
        try:
            response = await self.stub.TalkoLogin(request)
            logger.info(f"TalkoLogin success for user: {response.user_id}")
            return {
                "user_id": response.user_id,
                "partner_id": response.partner_id,
                "role_id": response.role_id,
                "role_hierarchy": response.role_hierarchy,
                "email": response.email,
                "name": response.name,
                "is_active": response.is_active,
                "is_talko_enabled": response.is_talko_enabled,
            }
        except AioRpcError as exc:
            if exc.code() == grpc.StatusCode.UNAUTHENTICATED:
                logger.info("TalkoLogin rejected: bad credentials")
                return None
            logger.error(f"gRPC error during TalkoLogin: {exc}")
            raise

    @TalkoGRPCClient.call_with_retry
    async def get_user_child_hierarchy(self, user_ids) -> dict:
        """Fetches child user hierarchies for one or multiple user IDs."""
        user_ids_list = console_id_list(user_ids)
        # mcontext = auth_pb2.MContext(correlation_id=correlation_id)
        logger.info(f"Sending GetUserChildHierarchy request for user_ids: {user_ids_list}")

        request = auth_pb2.GetUserChildHierarchyRequest(user_ids=user_ids_list)

        try:
            response = await self.stub.GetUserChildHierarchy(request)
            logger.info(f"Received child hierarchies for user_ids: {user_ids_list}")

            child_hierarchy_dict = {
                hierarchy.user_id: {
                    "user_id": hierarchy.user_id,
                    "child_ids": list(hierarchy.child_ids),
                }
                for hierarchy in response.child_hierarchy
            }
            return child_hierarchy_dict
        except AioRpcError as exc:
            logger.error(f"Error during GetUserChildHierarchy call: {exc}")
            return {}

    @TalkoGRPCClient.call_with_retry
    async def get_user_child_details(self, user_id):
        logger.info(f"Sending GetUserChildHierarchy request for user_id: {user_id}")

        # Create the request with MContext and user_id
        # mcontext = auth_pb2.MContext(correlation_id=correlation_id)
        request = auth_pb2.GetUserChildDetailsRequest(user_id=console_id_str(user_id))

        try:
            response = await self.stub.GetUserChildDetails(request)
            logger.info(f"Received child user list for user_id: {user_id}: {response.user_detail}")

            child_user_dict = {
                user.user_id: {
                    "user_id": user.user_id,
                    "name": user.name,
                    "is_active": user.is_active,
                    "is_suspended": user.is_suspended,
                }
                for user in response.user_detail
            }
            return child_user_dict
        except AioRpcError as exc:
            logger.error(f"Error during GetUserChildHierarchy call: {exc}")
            return {}

    @TalkoGRPCClient.call_with_retry
    async def get_user_details(self, user_id):
        logger.info(f"Sending GetUserDetails request for user_id: {user_id}")

        # Create the request with MContext and user_id
        # mcontext = auth_pb2.MContext(correlation_id=correlation_id)
        request = auth_pb2.GetUserDetailsRequest(user_id=console_id_str(user_id))

        try:
            response = await self.stub.GetUserDetails(request)
            logger.info(f"Received user details for user_id: {user_id}: {response.user_profile}")
            user = response.user_profile
            user_details = {
                "user_id": user.user_id,
                "name": user.name,
                "email": user.email,
                "partner_id": user.partner_id,
                "role_hierarchy_level": user.role_hierarchy_level,
            }
            return user_details
        except AioRpcError as exc:
            logger.error(f"Error during GetUserDetails call: {exc}")
            return {}

    @TalkoGRPCClient.call_with_retry
    async def get_user_permissions(self, user_id):
        logger.info(f"Sending GetUserPermissions request for user_id: {user_id}")

        # Create the request with MContext and user_id
        request = auth_pb2.GetUserPermissionsRequest(user_id=console_id_str(user_id))

        try:
            response = await self.stub.GetUserPermissions(request)
            logger.info(f"Received permissions for user_id: {user_id}: {response.permissions}")
            return list(response.permissions)
        except AioRpcError as exc:
            logger.error(f"Error during GetUserPermissions call: {exc}")
            return []

    @TalkoGRPCClient.call_with_retry
    async def get_user_roles(self, user_id):
        logger.info(f"Sending GetUserRoles request for user_id: {user_id}")

        # Create the request with MContext and user_id
        request = auth_pb2.GetUserRoleRequest(user_id=console_id_str(user_id))

        try:
            response = await self.stub.GetUserRole(request)
            logger.info(f"Received roles for user_id: {user_id}: {response.role}")
            return {
                "hierarchy": response.hierarchy,
                "roles": response.role,
            }
        except AioRpcError as exc:
            logger.error(f"Error during GetUserRoles call: {exc}")
            return {}

    @TalkoGRPCClient.call_with_retry
    async def get_workspace_users_details(self, user_ids):
        user_ids: list = console_id_list(user_ids)

        logger.info(f"Sending GetUserChildHierarchy request for user_id: {user_ids}")

        request = auth_pb2.GetUsersDetailsRequest(user_ids=user_ids)

        try:
            # Proto RPC name is external (console-service) — do not rename.
            response = await self.stub.GetServiceBoardUsersDetails(request)
            logger.info(f"Received child user list for user_id: {user_ids}: {response.user_detail}")

            child_user_dict = {
                user.user_id: {
                    "user_id": user.user_id,
                    "name": user.name,
                    "is_active": user.is_active,
                    "is_suspended": user.is_suspended,
                    "role": getattr(user, "role", None),
                    "role_hierarchy": getattr(user, "role_hierarchy", None),
                    "email": user.email,
                }
                for user in response.user_detail
            }
            return child_user_dict
        except AioRpcError as exc:
            logger.error(f"Error during GetUserChildHierarchy call: {exc}")
            return {}

    @TalkoGRPCClient.call_with_retry
    async def get_partner_api_key(self, partner_id):
        logger.info(f"Getting API Key for Partner ID: {partner_id}")

        request = auth_pb2.GetPartnerApiKeyRequest(partner_id=console_id_str(partner_id))

        try:
            response = await self.stub.GetPartnerApiKey(request)
            logger.debug(f"Got the response for Partner API Key: {request}")

            if response.api_key == "None":
                return None
            return response.api_key
        except AioRpcError as exc:
            logger.error(f"Error during GetPartnerApiKey call: {exc}")
            return None

    async def create_user(self, name, email, password, partner_id, phone_number="", role_id="", parent_id=""):
        """Create a console-core user. Wraps console's AuthService.sing_up.

        Not retried: a retried ALREADY_EXISTS or a duplicate create on a
        timed-out-but-actually-succeeded attempt would be wrong to mask
        behind a blind retry. Raises AioRpcError on failure; caller decides
        policy.
        """
        logger.info(f"Sending CreateUser request for email: {email}")
        request = auth_pb2.CreateUserRequest(
            name=name,
            email=email,
            phone_number=phone_number,
            password=password,
            partner_id=console_id_str(partner_id),
            role_id=role_id,
            parent_id=parent_id,
        )
        response = await self.stub.CreateUser(request)
        return {
            "user_id": response.user_id,
            "name": response.name,
            "email": response.email,
            "partner_id": response.partner_id,
            "role_id": response.role_id,
        }

    async def reset_password(self, acting_user_id, email, new_password, current_password=""):
        """Reset a user's password. Wraps console's AuthService.reset_password.

        Not retried, same reasoning as create_user.
        """
        logger.info(f"Sending ResetPassword request for email: {email}")
        request = auth_pb2.ResetPasswordRpcRequest(
            acting_user_id=console_id_str(acting_user_id),
            email=email,
            current_password=current_password,
            new_password=new_password,
        )
        response = await self.stub.ResetPassword(request)
        return response.message

    @TalkoGRPCClient.call_with_retry
    async def get_partner_roles(self, partner_id):
        """List a partner's role catalog (for a role picker). Read-only, retried."""
        logger.info(f"Sending GetPartnerRoles request for partner_id: {partner_id}")
        request = auth_pb2.GetPartnerRolesRequest(partner_id=console_id_str(partner_id))
        try:
            response = await self.stub.GetPartnerRoles(request)
            return [
                {
                    "id": role.id,
                    "name": role.name,
                    "slug": role.slug,
                    "hierarchy": role.hierarchy,
                    "is_internal": role.is_internal,
                    "is_active": role.is_active,
                    "data_scope": role.data_scope,
                }
                for role in response.roles
            ]
        except AioRpcError as exc:
            logger.error(f"Error during GetPartnerRoles call: {exc}")
            return []

    @TalkoGRPCClient.call_with_retry
    async def list_partners(self, is_active_only: bool | None = None) -> list[dict]:
        """Every partner console-core knows about — read-only, the starting
        point for building an email -> partner_id console-identity index
        (mirrors voiceai's own Phase 2 backfill census)."""
        logger.info(f"Sending ListPartners request (is_active_only={is_active_only})")
        kwargs = {} if is_active_only is None else {"is_active_only": is_active_only}
        request = auth_pb2.ListPartnersRequest(**kwargs)
        try:
            response = await self.stub.ListPartners(request)
            return [
                {"partner_id": p.partner_id, "name": p.name, "is_active": p.is_active}
                for p in response.partners
            ]
        except AioRpcError as exc:
            logger.error(f"Error during ListPartners call: {exc}")
            return []

    @TalkoGRPCClient.call_with_retry
    async def get_active_users_by_partner_id(self, partner_id) -> list[dict]:
        """Every active user under one partner — read-only, paired with
        list_partners since there is no bulk email-lookup RPC."""
        pid = console_id_str(partner_id)
        logger.info(f"Sending GetActiveUsersByPartnerId request for partner_id: {pid}")
        request = auth_pb2.GetUserDetailsByPartnerIdRequest(partner_id=pid)
        try:
            response = await self.stub.GetActiveUsersByPartnerId(request)
            return [
                {
                    "user_id": u.id,
                    "name": u.name,
                    "email": u.email,
                    "role": u.role,
                    "role_hierarchy": u.role_hierarchy,
                    "role_data_scope": u.role_data_scope,
                }
                for u in response.users
            ]
        except AioRpcError as exc:
            logger.error(f"Error during GetActiveUsersByPartnerId call: {exc}")
            return []
