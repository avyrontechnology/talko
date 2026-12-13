from grpc.aio import AioRpcError

from src.grpc_client.console_ids import console_id_str
from src.grpc_client.grpc_client import TalkoGRPCClient
from src.loggers.talko_service_logger import TalkoServiceLogger
from src.pub import user_pb2, user_pb2_grpc

logger = TalkoServiceLogger.get_logger()


class TalkoUserServiceClient(TalkoGRPCClient):
    def __init__(self):
        super().__init__()
        self.stub = user_pb2_grpc.UserServiceStub(self.channel)

    @TalkoGRPCClient.call_with_retry
    async def get_users_availability_status(self, user_ids: int | list[int]) -> dict[int, str]:
        """Fetches current availability status for one or multiple user IDs."""
        user_ids_list = [user_ids] if isinstance(user_ids, int) else user_ids
        logger.info(f"Sending GetUsersAvailabilityStatus request for user_ids: {user_ids_list}")

        request = user_pb2.GetUsersAvailabilityStatusRequest(user_ids=user_ids_list)

        try:
            response = await self.stub.GetUsersAvailabilityStatus(request)
            logger.info(f"Received availability status for user_ids: {user_ids_list}")

            return {status.user_id: status.current_status for status in response.users_availability_status}
        except AioRpcError as exc:
            logger.error(f"Error during GetUsersAvailabilityStatus call: {exc}")
            return {}

    async def update_user_role(self, acting_user_id, user_id, role_id):
        """Change a user's role. Wraps console's UserService.update_user.

        Not retried, same write-safety reasoning as the auth client's
        create_user/reset_password. Raises AioRpcError on failure.
        """
        logger.info(f"Sending UpdateUserRole request for user_id: {user_id}")
        request = user_pb2.UpdateUserRoleRequest(
            acting_user_id=console_id_str(acting_user_id),
            user_id=console_id_str(user_id),
            role_id=role_id,
        )
        response = await self.stub.UpdateUserRole(request)
        return {"user_id": response.user_id, "role_id": response.role_id, "message": response.message}

    async def delete_user(self, acting_user_id, user_id):
        """Soft-delete a user. Wraps console's UserService.delete_user_by_id.

        Not retried, same write-safety reasoning as update_user_role.
        """
        logger.info(f"Sending DeleteUser request for user_id: {user_id}")
        request = user_pb2.DeleteUserRequest(
            acting_user_id=console_id_str(acting_user_id), user_id=console_id_str(user_id)
        )
        response = await self.stub.DeleteUser(request)
        return response.message
