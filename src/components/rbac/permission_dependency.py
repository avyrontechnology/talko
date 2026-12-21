from dependency_injector.wiring import Provide, inject
from fastapi import HTTPException, Request

# from src.components.common.auth import AuthUtility
from src.components.rbac.constants import TalkoPermissionErrorText
from src.components.rbac.superadmin import resolve_talko_permission
from src.core.container import TalkoContainer
from src.core.redis import TalkoRedisCache
from src.grpc_client.constants import TalkoGrpcServices
from src.grpc_client.rpc_service_factory import TalkoRPCServiceFactory
from src.loggers.talko_service_logger import TalkoServiceLogger


def key_scope_allows(scopes: list[str] | None, permission_name: str) -> bool:
    """Whether a central API key's scopes grant ``permission_name`` (e.g. ``talko:get_leads``).

    Grants: the exact slug, ``*``, or the service wildcard (``talko:*``). Nothing else —
    a key with no scopes can do nothing.
    """
    granted = set(scopes or [])
    service = permission_name.split(":", 1)[0]
    return bool(granted & {permission_name, "*", f"{service}:*"})


class TalkoPermissionDependency:
    """
    This dependency dynamically checks the permission based on its own class name.
    """

    def __init__(self, permission_name: str):
        self.permission_name: str = permission_name

    @inject
    async def __call__(
        self,
        request: Request,
        redis_pool: TalkoRedisCache = Provide[TalkoContainer.redis_pool],
        logger: TalkoServiceLogger = Provide[TalkoContainer.logger],
    ):

        logger.debug(f"checking permission: {self.permission_name}")

        try:
            #  current_user is available in request's state (Extracted from the token)
            current_user_details = request.state.user
            # API-KEY authenticated requests are partner-scoped, not user-scoped.
            # They have no user_id, so the user-permission RBAC check doesn't apply.
            # Bypass it here and let them through.
            if current_user_details.get("is_api_key_auth"):
                if current_user_details.get("audiences"):
                    # spec-0090: central keys are scope-enforced (fail closed). Legacy keys
                    # (no audiences) keep the partner-wide bypass until they are rotated.
                    if not key_scope_allows(current_user_details.get("scopes"), self.permission_name):
                        logger.error(
                            "API key scope denied: {} not in key scopes (partner_id={})".format(
                                self.permission_name, current_user_details.get("partner_id")
                            )
                        )
                        raise HTTPException(status_code=403, detail=TalkoPermissionErrorText.PERMISSION_DENIED)
                    return
                logger.info(
                    "API-KEY auth detected for partner_id={}. Bypassing user-permission "
                    "check for permission: {}".format(current_user_details.get("partner_id"), self.permission_name)
                )
                return
            # Talko-native users carry no console permissions — resolve locally
            # from their Talko role (superadmin/maintainer/viewer). Console
            # JWT users fall through to the gRPC check below, unchanged.
            if current_user_details.get("is_talko_auth"):
                try:
                    route_name = request.scope["route"].name
                except Exception:
                    route_name = ""
                allowed = resolve_talko_permission(
                    role=current_user_details.get("user_role") or "",
                    route_name=route_name or "",
                    http_method=request.method,
                    is_superadmin=bool(current_user_details.get("is_superadmin")),
                )
                if not allowed:
                    logger.error(
                        "Talko role permission denied: role={} route={} method={}".format(
                            current_user_details.get("user_role"),
                            route_name,
                            request.method,
                        )
                    )
                    raise HTTPException(status_code=403, detail=TalkoPermissionErrorText.PERMISSION_DENIED)
                logger.info(
                    "Talko role permission granted: role={} permission={}".format(
                        current_user_details.get("user_role"), self.permission_name
                    )
                )
                return
            current_user_id = current_user_details.get("user_id")
            grpc_client = TalkoRPCServiceFactory.get_optional_service(TalkoGrpcServices.AUTH)
            user_permissions = await grpc_client.get_user_permissions(current_user_id)
            logger.info(f"user-{current_user_id} have permissions {user_permissions}")

            # Check if the required permission is in the user's permissions list
            if self.permission_name not in user_permissions:
                logger.error(f"Permission denied: {self.permission_name} not in user's permissions")
                raise HTTPException(status_code=403, detail=TalkoPermissionErrorText.PERMISSION_DENIED)

            logger.info(f"Permission granted for user: {current_user_id} with permission: {self.permission_name}")
        except HTTPException as http_forbidden:
            raise http_forbidden

        except Exception as exc:
            logger.error(f"Permission check failed: {str(exc)}")
            raise HTTPException(status_code=404, detail=TalkoPermissionErrorText.INTERNAL_SERVER_ERROR)
