from grpc.aio import AioRpcError

from src.grpc_client.grpc_client import TalkoGRPCClient
from src.loggers.talko_service_logger import TalkoServiceLogger
from src.pub import api_key_service_pb2, api_key_service_pb2_grpc

logger = TalkoServiceLogger.get_logger()


class TalkoApiKeyServiceClient(TalkoGRPCClient):
    def __init__(self):
        super().__init__()
        self.stub = api_key_service_pb2_grpc.ApiKeyServiceStub(self.channel)

    @TalkoGRPCClient.call_with_retry
    async def validate_api_key(self, api_key: str):
        logger.info("Sending ValidateApiKey request")
        request = api_key_service_pb2.ValidateApiKeyRequest(key=api_key)
        try:
            response = await self.stub.ValidateApiKey(request)
            logger.info(f"ValidateApiKey response: is_active={response.is_active}")
            if not response.is_active:
                return None
            return {
                "id": response.id,
                "key": response.key,
                "partner_id": response.partner_id,
                "is_active": response.is_active,
                # spec-0090: empty audiences = legacy key valid for any product
                "scopes": list(response.scopes),
                "audiences": list(response.audiences),
                "expires_at": response.expires_at or None,
                "key_prefix": response.key_prefix,
            }
        except AioRpcError as exc:
            logger.error(f"gRPC error during ValidateApiKey: {exc}")
            raise
