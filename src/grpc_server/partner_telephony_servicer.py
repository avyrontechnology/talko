import inspect
import re

from grpc import StatusCode

from src.components.call_management.dto import TalkoContract as CallContract
from src.core.container import TalkoContainer
from src.loggers.talko_service_logger import TalkoServiceLogger
from src.pub import partner_telephony_pb2, partner_telephony_pb2_grpc

logger = TalkoServiceLogger.get_logger()


class _Unauthenticated(Exception):
    pass


async def _resolve(provider_call):
    """Call a container provider and await it if it resolved async.

    Depends(Provide[...]) (FastAPI's DI path) awaits nested async
    providers transparently; calling a container provider directly, as
    here, does not — some factories in this graph (call_service,
    partner_api_key_service) have an async dependency somewhere in their
    chain and hand back an unawaited Future/coroutine, others
    (did_service) don't. Handling both keeps this correct regardless of
    which specific providers happen to resolve async.
    """
    result = provider_call()
    if inspect.isawaitable(result):
        return await result
    return result


FINAL_CALL_STATUSES = frozenset({"answered", "missed"})
EXTERNAL_REF_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class PartnerTelephonyServicer(partner_telephony_pb2_grpc.PartnerTelephonyServiceServicer):
    """gRPC replacement for the REST endpoints voiceai's trunk/engine used to
    call directly: POST /call, GET /dids/list-dids, GET /dids/list-ai-agent-dids.
    """

    def __init__(self, container: TalkoContainer):
        self.__container = container

    async def __resolve_partner_id(self, talko_api_key: str) -> str:
        api_key_service = await _resolve(self.__container.partner_api_key_service)
        resolved = await api_key_service.validate_and_get_partner(talko_api_key)
        if resolved is None:
            raise _Unauthenticated("Invalid Talko partner key.")
        return resolved["partner_id"]

    async def PlaceCall(self, request, context):
        try:
            external_ref = request.external_ref if request.HasField("external_ref") else None
            if external_ref is not None and not EXTERNAL_REF_PATTERN.match(external_ref):
                await context.abort(StatusCode.INVALID_ARGUMENT, "external_ref must be 1-64 chars of [A-Za-z0-9_-].")
            partner_id = request.partner_id or await self.__resolve_partner_id(request.talko_api_key)
            call_data = CallContract.CallCreate(
                to_number=request.to_number,
                dedicated_did=request.dedicated_did,
                enable_ai_bridge=True,
                context_data={
                    "voiceai_agent_id": request.voiceai_agent_id,
                    **({"external_ref": external_ref} if external_ref else {}),
                    **(
                        {"max_call_duration_seconds": request.max_call_seconds}
                        if request.HasField("max_call_seconds") and request.max_call_seconds > 0
                        else {}
                    ),
                },
            )
            call_service = await _resolve(self.__container.call_service)
            response: CallContract.CallResponse = await call_service.initiate_call(
                call_data, user_id=None, partner_id=partner_id
            )
            return partner_telephony_pb2.PlaceCallResponse(call_id=response.id, message=response.message)
        except _Unauthenticated as exc:
            await context.abort(StatusCode.UNAUTHENTICATED, str(exc))
        except Exception as exc:
            logger.error(f"PlaceCall failed: {exc}")
            await context.abort(StatusCode.INTERNAL, "Call initiation failed.")

    async def GetCallByRef(self, request, context):
        """Read-only: one call's result by external_ref, scoped to the partner. `finished` is True only for final CDRs."""
        if not request.partner_id or not EXTERNAL_REF_PATTERN.match(request.external_ref):
            await context.abort(StatusCode.INVALID_ARGUMENT, "partner_id and a valid external_ref are required.")
        try:
            repository = await _resolve(self.__container.cdr_repository)
            cdr = await repository.find_cdr_by_external_ref(request.partner_id, request.external_ref)
            if not cdr:
                return partner_telephony_pb2.GetCallByRefResponse(found=False)
            status = str(cdr.get("call_status") or "")
            return partner_telephony_pb2.GetCallByRefResponse(
                found=True,
                finished=status in FINAL_CALL_STATUSES,
                call_id=str(cdr.get("call_id") or ""),
                call_status=status,
                talk_time=int(cdr.get("talk_time") or 0),
                total_call_duration=int(cdr.get("total_call_duration") or 0),
                call_recording=str(cdr.get("call_recording") or ""),
                hangup_cause=str(cdr.get("hangup_cause") or ""),
                hangup_by=str(cdr.get("hangup_by") or ""),
            )
        except Exception as exc:
            logger.error(f"GetCallByRef failed: {exc}")
            await context.abort(StatusCode.INTERNAL, "Call lookup failed.")

    async def ListDids(self, request, context):
        try:
            partner_id = await self.__resolve_partner_id(request.talko_api_key)
            did_service = await _resolve(self.__container.did_service)
            result = await did_service.list_dids(partner_id=partner_id, limit=request.limit or 200)
            dids = [
                partner_telephony_pb2.DidItem(
                    did_number=str(item.get("did_number", "")),
                    status=str(item.get("status", "")),
                    partner_id=str(item.get("partner_id", "")),
                )
                for item in result.get("dids", [])
            ]
            return partner_telephony_pb2.ListDidsResponse(message="Success", dids=dids)
        except _Unauthenticated as exc:
            await context.abort(StatusCode.UNAUTHENTICATED, str(exc))
        except Exception as exc:
            logger.error(f"ListDids failed: {exc}")
            await context.abort(StatusCode.INTERNAL, "Listing DIDs failed.")

    async def ListAiAgentDids(self, request, context):
        try:
            did_service = await _resolve(self.__container.did_service)
            items = await did_service.list_ai_agent_dids(request.partner_id)
            dids = [
                partner_telephony_pb2.DidItem(
                    did_number=str(item.get("did_number", "")),
                    status=str(item.get("status", "")),
                    partner_id=request.partner_id,
                )
                for item in items
            ]
            return partner_telephony_pb2.ListAiAgentDidsResponse(message="Success", dids=dids)
        except Exception as exc:
            logger.error(f"ListAiAgentDids failed: {exc}")
            await context.abort(StatusCode.INTERNAL, "Listing AI-agent DIDs failed.")
