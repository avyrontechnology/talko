from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, Request, status

from src.components.common.constants import TalkoCurrentUserMap
from src.components.common.responses import (
    TalkoBadRequestResponse,
    TalkoForbiddenPermissionResponse,
    TalkoInternalServerErrorResponse,
    TalkoResourceCreatedResponse,
    TalkoSuccessNoContentResponse,
    TalkoSuccessResponse,
    TalkoUnauthorizedResponse,
)
from src.components.rbac.superadmin import is_superadmin
from src.components.user_auth.dto import TalkoContract
from src.components.user_auth.services import (
    TalkoInactiveUserError,
    TalkoInvalidCredentialsError,
    TalkoUserAuthService,
    TalkoUserExistsError,
)
from src.core.container import TalkoContainer
from src.grpc_client.constants import TalkoGrpcServices
from src.grpc_client.rpc_service_factory import TalkoRPCServiceFactory
from src.loggers.talko_service_logger import TalkoServiceLogger


class TalkoUserAuthController:
    """Talko-native accounts: public signup/login, superadmin user mgmt."""

    router = APIRouter()

    @router.post(
        "/auth/signup",
        response_model=TalkoContract.UserResponse,
        status_code=status.HTTP_201_CREATED,
    )
    @inject
    async def signup(
        payload: TalkoContract.Signup,
        user_auth_service: TalkoUserAuthService = Depends(Provide[TalkoContainer.user_auth_service]),
        talko_service_logger: TalkoServiceLogger = Depends(Provide[TalkoContainer.logger]),
    ) -> dict:
        try:
            user = await user_auth_service.signup(payload)
            return TalkoResourceCreatedResponse(data=user)
        except TalkoUserExistsError as exc:
            talko_service_logger.warning(f"Talko signup conflict: {exc}")
            return TalkoBadRequestResponse(detail=str(exc))
        except ValueError as exc:
            return TalkoBadRequestResponse(detail=str(exc))
        except Exception as exc:
            talko_service_logger.error(f"Unexpected error on talko signup: {exc}")
            return TalkoInternalServerErrorResponse()

    @router.post("/auth/login", response_model=TalkoContract.TokenResponse)
    @inject
    async def login(
        payload: TalkoContract.Login,
        user_auth_service: TalkoUserAuthService = Depends(Provide[TalkoContainer.user_auth_service]),
        talko_service_logger: TalkoServiceLogger = Depends(Provide[TalkoContainer.logger]),
    ) -> dict:
        try:
            token = await user_auth_service.login(payload)
            return TalkoSuccessResponse(data=token)
        except TalkoInvalidCredentialsError as exc:
            return TalkoUnauthorizedResponse(detail=str(exc))
        except TalkoInactiveUserError as exc:
            return TalkoForbiddenPermissionResponse(detail=str(exc))
        except Exception as exc:
            talko_service_logger.error(f"Unexpected error on talko login: {exc}")
            return TalkoInternalServerErrorResponse()

    @router.post(
        "/auth/users",
        response_model=TalkoContract.UserResponse,
        status_code=status.HTTP_201_CREATED,
    )
    @inject
    async def create_user(
        payload: TalkoContract.AdminCreateUser,
        request: Request,
        user_auth_service: TalkoUserAuthService = Depends(Provide[TalkoContainer.user_auth_service]),
        talko_service_logger: TalkoServiceLogger = Depends(Provide[TalkoContainer.logger]),
    ) -> dict:
        """Superadmin-provisioned account (credentials handed over offline)."""
        try:
            grpc_client = TalkoRPCServiceFactory.get_optional_service(TalkoGrpcServices.AUTH)
            if not await is_superadmin(request, grpc_client, talko_service_logger):
                return TalkoForbiddenPermissionResponse(detail="User provisioning requires superadmin")
            user = await user_auth_service.create_user(payload)
            return TalkoResourceCreatedResponse(data=user)
        except TalkoUserExistsError as exc:
            return TalkoBadRequestResponse(detail=str(exc))
        except ValueError as exc:
            return TalkoBadRequestResponse(detail=str(exc))
        except Exception as exc:
            talko_service_logger.error(f"Unexpected error provisioning user: {exc}")
            return TalkoInternalServerErrorResponse()

    @router.get("/auth/users")
    @inject
    async def list_users(
        request: Request,
        user_auth_service: TalkoUserAuthService = Depends(Provide[TalkoContainer.user_auth_service]),
        talko_service_logger: TalkoServiceLogger = Depends(Provide[TalkoContainer.logger]),
    ) -> dict:
        try:
            grpc_client = TalkoRPCServiceFactory.get_optional_service(TalkoGrpcServices.AUTH)
            if not await is_superadmin(request, grpc_client, talko_service_logger):
                return TalkoForbiddenPermissionResponse(detail="User management requires superadmin")
            return TalkoSuccessResponse(data=await user_auth_service.list_users())
        except Exception as exc:
            talko_service_logger.error(f"Unexpected error listing users: {exc}")
            return TalkoInternalServerErrorResponse()

    @router.patch("/auth/users/{user_id}")
    @inject
    async def update_user(
        user_id: str,
        payload: TalkoContract.UpdateUser,
        request: Request,
        user_auth_service: TalkoUserAuthService = Depends(Provide[TalkoContainer.user_auth_service]),
        talko_service_logger: TalkoServiceLogger = Depends(Provide[TalkoContainer.logger]),
    ) -> dict:
        try:
            grpc_client = TalkoRPCServiceFactory.get_optional_service(TalkoGrpcServices.AUTH)
            if not await is_superadmin(request, grpc_client, talko_service_logger):
                return TalkoForbiddenPermissionResponse(detail="User management requires superadmin")
            acting_user_id = (getattr(request.state, "user", None) or {}).get(TalkoCurrentUserMap.USER_ID)
            updated = await user_auth_service.update_user(user_id, payload, acting_user_id=acting_user_id)
            if updated is None:
                return TalkoBadRequestResponse(detail="User not found")
            return TalkoSuccessResponse(data=updated)
        except ValueError as exc:
            return TalkoBadRequestResponse(detail=str(exc))
        except Exception as exc:
            talko_service_logger.error(f"Unexpected error updating user: {exc}")
            return TalkoInternalServerErrorResponse()

    @router.delete("/auth/users/{user_id}")
    @inject
    async def delete_user(
        user_id: str,
        request: Request,
        user_auth_service: TalkoUserAuthService = Depends(Provide[TalkoContainer.user_auth_service]),
        talko_service_logger: TalkoServiceLogger = Depends(Provide[TalkoContainer.logger]),
    ) -> dict:
        try:
            grpc_client = TalkoRPCServiceFactory.get_optional_service(TalkoGrpcServices.AUTH)
            if not await is_superadmin(request, grpc_client, talko_service_logger):
                return TalkoForbiddenPermissionResponse(detail="User management requires superadmin")
            acting_user_id = (getattr(request.state, "user", None) or {}).get(TalkoCurrentUserMap.USER_ID)
            deleted = await user_auth_service.delete_user(user_id, acting_user_id=acting_user_id)
            if not deleted:
                return TalkoBadRequestResponse(detail="User not found")
            return TalkoSuccessNoContentResponse()
        except ValueError as exc:
            return TalkoBadRequestResponse(detail=str(exc))
        except Exception as exc:
            talko_service_logger.error(f"Unexpected error deleting user: {exc}")
            return TalkoInternalServerErrorResponse()

    @router.post("/auth/users/me/change-password")
    @inject
    async def change_password(
        payload: TalkoContract.ChangePassword,
        request: Request,
        user_auth_service: TalkoUserAuthService = Depends(Provide[TalkoContainer.user_auth_service]),
        talko_service_logger: TalkoServiceLogger = Depends(Provide[TalkoContainer.logger]),
    ) -> dict:
        """Self-service only — the caller changes their own password."""
        try:
            user_id = (getattr(request.state, "user", None) or {}).get(TalkoCurrentUserMap.USER_ID)
            if not user_id:
                return TalkoUnauthorizedResponse(detail="Login required")
            await user_auth_service.change_password(user_id, payload)
            return TalkoSuccessNoContentResponse()
        except TalkoInvalidCredentialsError as exc:
            return TalkoUnauthorizedResponse(detail=str(exc))
        except ValueError as exc:
            return TalkoBadRequestResponse(detail=str(exc))
        except Exception as exc:
            talko_service_logger.error(f"Unexpected error changing password: {exc}")
            return TalkoInternalServerErrorResponse()
