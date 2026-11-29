import grpc

from src.core.container import TalkoContainer
from src.core.environment import TalkoENV
from src.grpc_server.auth_interceptor import ApiKeyServerInterceptor
from src.grpc_server.partner_telephony_servicer import PartnerTelephonyServicer
from src.loggers.talko_service_logger import TalkoServiceLogger
from src.pub import partner_telephony_pb2_grpc

logger = TalkoServiceLogger.get_logger()


async def start_grpc_server(container: TalkoContainer) -> grpc.aio.Server:
    """Start talko's gRPC server (voiceai -> talko, PartnerTelephonyService)."""
    server = grpc.aio.server(interceptors=[ApiKeyServerInterceptor(TalkoENV.TALKO_GRPC_API_KEY)])
    partner_telephony_pb2_grpc.add_PartnerTelephonyServiceServicer_to_server(
        PartnerTelephonyServicer(container), server
    )
    address = f"[::]:{TalkoENV.TALKO_GRPC_PORT}"
    server.add_insecure_port(address)
    await server.start()
    logger.info(f"gRPC server listening on {address}")
    return server
