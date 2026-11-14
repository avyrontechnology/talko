from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, Request, status

from src.components.call_agent_map.dto import TalkoContract
from src.components.call_agent_map.messages import (
    BAD_REQUEST,
    IS_ACTIVE_UPDATE_SUCCESS,
    SOMETHING_WENT_WRONG,
)
from src.components.call_agent_map.services import TalkoAgentMappingService
from src.components.common.responses import (
    TalkoBadRequestResponse,
    TalkoInternalServerErrorResponse,
    TalkoResourceCreatedResponse,
    TalkoResourceNotFoundResponse,
    TalkoSuccessResponse,
)
from src.components.rbac.permission_dependency import TalkoPermissionDependency
from src.components.rbac.permission_injector import permission_check
from src.components.common.types import PartnerId
from src.core.container import TalkoContainer
from src.exceptions import TalkoBadRequestError, TalkoResourceNotFound
from src.loggers.talko_service_logger import TalkoServiceLogger


class TalkoCallAgentMappingController:
    """Controller to handle call-related API endpoints."""

    router = APIRouter()

    @router.post(
        "",
        response_model=TalkoContract.AgentDidMappingCreationResponse,
        status_code=status.HTTP_201_CREATED,
    )
    @permission_check(TalkoPermissionDependency)
    @inject
    async def create_agent_did_mapping(
        request: Request,
        call_agent_data: TalkoContract.AgentDidMappingCreate,
        call_agent_service: TalkoAgentMappingService = Depends(Provide[TalkoContainer.call_agent_mapping_service]),
        talko_service_logger: TalkoServiceLogger = Depends(Provide[TalkoContainer.logger]),
    ) -> TalkoContract.AgentDidMappingCreationResponse:
        try:
            talko_service_logger.info(f"Received call agent mapping creation request: {call_agent_data}")
            mapping_response: TalkoContract.AgentDidMappingCreationResponse = (
                await call_agent_service.create_agent_did_mapping(
                    call_agent_data.agent_id,
                    call_agent_data.partner_id,
                )
            )
            return TalkoResourceCreatedResponse(data=mapping_response)
        except ValueError as e:
            talko_service_logger.error(f"Error in creation of agent mapping: {str(e)}")
            return TalkoBadRequestResponse(detail=SOMETHING_WENT_WRONG)
        except TalkoResourceNotFound as e:
            talko_service_logger.error(f"Resource not found while creating agent mapping: {str(e)}")
            return TalkoResourceNotFoundResponse(detail=SOMETHING_WENT_WRONG)
        except TalkoBadRequestError as e:
            talko_service_logger.error(f"Bad request while creating agent mapping: {str(e)}")
            return TalkoBadRequestResponse(detail=BAD_REQUEST)
        except Exception as e:
            talko_service_logger.error(f"Unexpected error occurred while creating agent mapping: {str(e)}")
            return TalkoInternalServerErrorResponse(detail=SOMETHING_WENT_WRONG)

    @router.get(
        "",
        response_model=list[TalkoContract.AgentDidMappingResponse],
    )
    @permission_check(TalkoPermissionDependency)
    @inject
    async def get_all_agent_did_mapping(
        request: Request,
        call_agent_data: TalkoContract.AgentDidMappingCreate,
        call_agent_service: TalkoAgentMappingService = Depends(Provide[TalkoContainer.call_agent_mapping_service]),
        talko_service_logger: TalkoServiceLogger = Depends(Provide[TalkoContainer.logger]),
    ) -> list[TalkoContract.AgentDidMappingResponse]:
        try:
            talko_service_logger.info(f"Call agent mapping get all data request: {call_agent_data}")
            mapping_response: TalkoContract.AgentDidMappingCreationResponse = (
                await call_agent_service.get_all_agent_did_mapping()
            )
            return TalkoSuccessResponse(data=mapping_response)
        except ValueError as e:
            talko_service_logger.error(f"Error in getting all agent mapping: {str(e)}")
            return TalkoBadRequestResponse(detail=BAD_REQUEST)
        except TalkoResourceNotFound as e:
            talko_service_logger.error(f"Resource not found while getting all agent mapping: {str(e)}")
            return TalkoResourceNotFoundResponse(detail=SOMETHING_WENT_WRONG)
        except TalkoBadRequestError as e:
            talko_service_logger.error(f"Bad request while getting all agent mapping: {str(e)}")
            return TalkoBadRequestResponse(detail=BAD_REQUEST)
        except Exception as e:
            talko_service_logger.error(f"Unexpected error occurred while getting all agent mapping: {str(e)}")
            return TalkoInternalServerErrorResponse(detail=SOMETHING_WENT_WRONG)

    # routes for agent to workspace mapping
    @router.post(
        "/workspace-mapping",
        response_model=TalkoContract.AgentWorkspaceMappingCreationResponse,
        status_code=status.HTTP_201_CREATED,
    )
    @permission_check(TalkoPermissionDependency)
    @inject
    async def create_agent_workspace_mapping(
        request: Request,
        call_agent_data: TalkoContract.AgentWorkspaceMappingCreate,
        call_agent_service: TalkoAgentMappingService = Depends(Provide[TalkoContainer.call_agent_mapping_service]),
        talko_service_logger: TalkoServiceLogger = Depends(Provide[TalkoContainer.logger]),
    ) -> TalkoContract.AgentWorkspaceMappingCreationResponse:
        try:
            talko_service_logger.info(f"Received call agent mapping creation request: {call_agent_data}")
            mapping_response: TalkoContract.AgentWorkspaceMappingCreationResponse = (
                await call_agent_service.create_agent_workspace_mapping(
                    call_agent_data.partner_id,
                    call_agent_data.workspace_id,
                    call_agent_data.agent_id,
                    call_agent_data.agent_number,
                )
            )
            return TalkoResourceCreatedResponse(data=mapping_response)
        except ValueError as e:
            talko_service_logger.error(f"Error in creation of agent mapping: {str(e)}")
            return TalkoBadRequestResponse(detail=BAD_REQUEST)
        except TalkoResourceNotFound as e:
            talko_service_logger.error(f"Resource not found while creating agent mapping: {str(e)}")
            return TalkoResourceNotFoundResponse(detail=SOMETHING_WENT_WRONG)
        except TalkoBadRequestError as e:
            talko_service_logger.error(f"Bad request while creating agent mapping: {str(e)}")
            return TalkoBadRequestResponse(detail=BAD_REQUEST)
        except Exception as e:
            talko_service_logger.error(f"Unexpected error occurred while creating agent mapping: {str(e)}")
            return TalkoInternalServerErrorResponse(detail=SOMETHING_WENT_WRONG)

    @router.get(
        "/workspace-mapping",
        response_model=list[TalkoContract.AgentWorkspaceMappingResponse],
    )
    @permission_check(TalkoPermissionDependency)
    @inject
    async def get_agents_by_workspace(
        request: Request,
        workspace_id: int,
        partner_id: PartnerId,
        call_agent_service: TalkoAgentMappingService = Depends(Provide[TalkoContainer.call_agent_mapping_service]),
        talko_service_logger: TalkoServiceLogger = Depends(Provide[TalkoContainer.logger]),
    ) -> list[TalkoContract.AgentWorkspaceMappingResponse]:
        try:
            talko_service_logger.info(
                f"Request received to fetch agents for workspace_id={workspace_id}, partner_id={partner_id}"
            )

            mapping_response: list[
                TalkoContract.AgentWorkspaceMappingResponse
            ] = await call_agent_service.get_agents_by_workspace(workspace_id, partner_id)

            return TalkoSuccessResponse(data=mapping_response)

        except ValueError as e:
            talko_service_logger.error(f"Error fetching agents for workspace: {str(e)}")
            return TalkoBadRequestResponse(detail=BAD_REQUEST)

        except TalkoResourceNotFound as e:
            talko_service_logger.error(f"Resource not found while fetching agents: {str(e)}")
            return TalkoResourceNotFoundResponse(detail=SOMETHING_WENT_WRONG)

        except TalkoBadRequestError as e:
            talko_service_logger.error(f"Bad request while fetching agents: {str(e)}")
            return TalkoBadRequestResponse(detail=BAD_REQUEST)

        except Exception as e:
            talko_service_logger.error(f"Unexpected error occurred while fetching agents: {str(e)}")
            return TalkoInternalServerErrorResponse(detail=SOMETHING_WENT_WRONG)

    @router.patch(
        "/workspace-mapping/{partner_id}/{workspace_id}/status",
        status_code=status.HTTP_200_OK,
    )
    @inject
    async def update_agent_workspace_mapping_status(
        partner_id: PartnerId,
        workspace_id: int,
        is_active: bool,
        call_agent_service: TalkoAgentMappingService = Depends(Provide[TalkoContainer.call_agent_mapping_service]),
        talko_service_logger: TalkoServiceLogger = Depends(Provide[TalkoContainer.logger]),
    ):
        """
        Update the 'is_active' field for all agent-workspace mappings
        for a given partner_id and workspace_id.
        """
        try:
            updated_count = await call_agent_service.update_is_active_by_workspace_and_partner_id(
                partner_id, workspace_id, is_active
            )
            return TalkoSuccessResponse(
                data={
                    "message": IS_ACTIVE_UPDATE_SUCCESS.format(updated_count),
                    "updated_count": updated_count,
                }
            )
        except TalkoResourceNotFound as e:
            talko_service_logger.error(str(e))
            return TalkoResourceNotFoundResponse(detail=SOMETHING_WENT_WRONG)
        except Exception as e:
            talko_service_logger.error(
                f"Unexpected error updating 'is_active' for workspace_id={workspace_id}, partner_id={partner_id}: {str(e)}"
            )
            raise
