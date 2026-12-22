"""PartnerTelephonyServicer tests: fake container + real in-process gRPC server/client.

Mirrors the repo convention from grpc_client/tests/test_partner.py, but in
the server direction — a real client stub exercises the real servicer,
with a mocked container standing in for Mongo-backed services.
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import grpc
import pytest
import pytest_asyncio

from src.grpc_server.auth_interceptor import ApiKeyServerInterceptor
from src.grpc_server.partner_telephony_servicer import PartnerTelephonyServicer
from src.pub import partner_telephony_pb2, partner_telephony_pb2_grpc

VALID_KEY = "test-grpc-key"


def _future(value):
    """Wrap a value in an already-resolved Future.

    Production's real container returns an unawaited Future from some
    providers (call_service, partner_api_key_service) when called
    directly — not from Depends(Provide[...]), which awaits nested async
    providers transparently. A plain MagicMock return_value wouldn't
    reproduce that and would hide the exact bug this shape caught live
    (servicer called a method on a Future instead of the real service).
    """
    future = asyncio.get_event_loop().create_future()
    future.set_result(value)
    return future


def make_container(
    *,
    partner_lookup: dict | None = {"partner_id": "p-1", "api_key_id": "k-1"},
    call_response=None,
    list_dids_result: dict | None = None,
    ai_agent_dids: list | None = None,
):
    container = MagicMock()

    partner_api_key_svc = MagicMock()
    partner_api_key_svc.validate_and_get_partner = AsyncMock(return_value=partner_lookup)
    container.partner_api_key_service.return_value = _future(partner_api_key_svc)
    # Future wraps the real mock for the servicer to await; assertions in tests
    # need the mock itself (a Future has no .validate_and_get_partner), so stash
    # a direct reference too.
    container.partner_api_key_service.resolved = partner_api_key_svc

    call_svc = MagicMock()
    call_svc.initiate_call = AsyncMock(
        return_value=call_response or MagicMock(id="call-123", message="Call placed successfully")
    )
    container.call_service.return_value = _future(call_svc)
    container.call_service.resolved = call_svc

    # did_service resolves synchronously in production — no Future wrapper.
    container.did_service.return_value.list_dids = AsyncMock(
        return_value=list_dids_result
        or {"dids": [{"did_number": "919812345678", "status": "mapped", "partner_id": "p-1"}]}
    )
    container.did_service.return_value.list_ai_agent_dids = AsyncMock(
        return_value=ai_agent_dids
        if ai_agent_dids is not None
        else [{"did_number": "917965263087", "status": "available"}]
    )
    container.cdr_repository.return_value.find_cdr_by_external_ref = AsyncMock(return_value=None)
    return container


@pytest_asyncio.fixture
async def servicer_client(request):
    container = getattr(request, "param", None) or make_container()
    server = grpc.aio.server(interceptors=[ApiKeyServerInterceptor(VALID_KEY)])
    partner_telephony_pb2_grpc.add_PartnerTelephonyServiceServicer_to_server(
        PartnerTelephonyServicer(container), server
    )
    port = server.add_insecure_port("localhost:0")
    await server.start()
    channel = grpc.aio.insecure_channel(f"localhost:{port}")
    stub = partner_telephony_pb2_grpc.PartnerTelephonyServiceStub(channel)
    yield stub, container
    await channel.close()
    await server.stop(grace=0)


def _md(key=VALID_KEY):
    return (("x-api-key", key),)


class TestAuthInterceptor:
    @pytest.mark.asyncio
    async def test_rejects_missing_or_wrong_api_key(self, servicer_client):
        stub, _ = servicer_client
        with pytest.raises(grpc.aio.AioRpcError) as exc:
            await stub.ListAiAgentDids(
                partner_telephony_pb2.ListAiAgentDidsRequest(partner_id="p-1"),
                metadata=(("x-api-key", "wrong"),),
            )
        assert exc.value.code() == grpc.StatusCode.UNAUTHENTICATED

    @pytest.mark.asyncio
    async def test_rejects_no_metadata_at_all(self, servicer_client):
        stub, _ = servicer_client
        with pytest.raises(grpc.aio.AioRpcError) as exc:
            await stub.ListAiAgentDids(partner_telephony_pb2.ListAiAgentDidsRequest(partner_id="p-1"))
        assert exc.value.code() == grpc.StatusCode.UNAUTHENTICATED


class TestPlaceCall:
    @pytest.mark.asyncio
    async def test_resolves_partner_from_api_key_and_places_call(self, servicer_client):
        stub, container = servicer_client
        resp = await stub.PlaceCall(
            partner_telephony_pb2.PlaceCallRequest(
                talko_api_key="tkp_live_abc",
                to_number="919812345678",
                dedicated_did="917900000000",
                voiceai_agent_id="agent-1",
            ),
            metadata=_md(),
        )
        assert resp.call_id == "call-123"
        container.call_service.resolved.initiate_call.assert_awaited_once()
        _, kwargs = container.call_service.resolved.initiate_call.call_args
        assert kwargs["partner_id"] == "p-1"

    @pytest.mark.asyncio
    async def test_external_ref_is_passed_through_context_data(self, servicer_client):
        stub, container = servicer_client
        await stub.PlaceCall(
            partner_telephony_pb2.PlaceCallRequest(
                talko_api_key="tkp_live_abc",
                to_number="919812345678",
                dedicated_did="917900000000",
                voiceai_agent_id="agent-1",
                external_ref="att_01-AB",
            ),
            metadata=_md(),
        )
        passed = container.call_service.resolved.initiate_call.call_args[0][0]
        assert passed.context_data == {"voiceai_agent_id": "agent-1", "external_ref": "att_01-AB"}

    @pytest.mark.asyncio
    async def test_max_call_seconds_is_passed_as_max_call_duration_seconds(self, servicer_client):
        stub, container = servicer_client
        await stub.PlaceCall(
            partner_telephony_pb2.PlaceCallRequest(
                talko_api_key="tkp_live_abc",
                to_number="919812345678",
                dedicated_did="917900000000",
                voiceai_agent_id="agent-1",
                max_call_seconds=120,
            ),
            metadata=_md(),
        )
        passed = container.call_service.resolved.initiate_call.call_args[0][0]
        assert passed.context_data == {"voiceai_agent_id": "agent-1", "max_call_duration_seconds": 120}

    @pytest.mark.asyncio
    async def test_without_external_ref_context_data_is_unchanged(self, servicer_client):
        stub, container = servicer_client
        await stub.PlaceCall(
            partner_telephony_pb2.PlaceCallRequest(
                talko_api_key="tkp_live_abc",
                to_number="919812345678",
                dedicated_did="917900000000",
                voiceai_agent_id="agent-1",
            ),
            metadata=_md(),
        )
        passed = container.call_service.resolved.initiate_call.call_args[0][0]
        assert passed.context_data == {"voiceai_agent_id": "agent-1"}

    @pytest.mark.asyncio
    @pytest.mark.parametrize("bad", ["", "has space", "semi;colon", "x" * 65, "ünï"])
    async def test_invalid_external_ref_is_rejected_before_any_call(self, servicer_client, bad):
        stub, container = servicer_client
        with pytest.raises(grpc.aio.AioRpcError) as exc:
            await stub.PlaceCall(
                partner_telephony_pb2.PlaceCallRequest(
                    talko_api_key="tkp_live_abc",
                    to_number="919812345678",
                    dedicated_did="917900000000",
                    voiceai_agent_id="agent-1",
                    external_ref=bad,
                ),
                metadata=_md(),
            )
        assert exc.value.code() == grpc.StatusCode.INVALID_ARGUMENT
        container.call_service.resolved.initiate_call.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_places_call_regardless_of_vendor_type(self, servicer_client):
        """PlaceCall has no vendor-specific branching at all — it always just
        calls call_service.initiate_call(), which picks the vendor handler
        (Tata, Piopiy, etc.) internally via TalkoCallHelper.get_vendor_handler
        based on the partner's own config. This proves a Piopiy-backed
        partner needs zero changes here to work with PlaceCall."""
        stub, container = servicer_client
        resp = await stub.PlaceCall(
            partner_telephony_pb2.PlaceCallRequest(
                talko_api_key="tkp_live_abc",
                to_number="919812345678",
                dedicated_did="917900000000",
                voiceai_agent_id="agent-1",
            ),
            metadata=_md(),
        )
        assert resp.call_id == "call-123"
        passed_call_data = container.call_service.resolved.initiate_call.call_args[0][0]
        assert not hasattr(passed_call_data, "vendor_type")
        assert not hasattr(passed_call_data, "vendor_id")

    @pytest.mark.asyncio
    async def test_explicit_partner_id_skips_key_lookup(self, servicer_client):
        stub, container = servicer_client
        await stub.PlaceCall(
            partner_telephony_pb2.PlaceCallRequest(
                to_number="919812345678",
                dedicated_did="917900000000",
                voiceai_agent_id="agent-1",
                partner_id="p-explicit",
            ),
            metadata=_md(),
        )
        container.partner_api_key_service.resolved.validate_and_get_partner.assert_not_awaited()
        _, kwargs = container.call_service.resolved.initiate_call.call_args
        assert kwargs["partner_id"] == "p-explicit"

    @pytest.mark.asyncio
    async def test_invalid_partner_key_is_unauthenticated(self):
        container = make_container(partner_lookup=None)
        server = grpc.aio.server(interceptors=[ApiKeyServerInterceptor(VALID_KEY)])
        partner_telephony_pb2_grpc.add_PartnerTelephonyServiceServicer_to_server(
            PartnerTelephonyServicer(container), server
        )
        port = server.add_insecure_port("localhost:0")
        await server.start()
        channel = grpc.aio.insecure_channel(f"localhost:{port}")
        stub = partner_telephony_pb2_grpc.PartnerTelephonyServiceStub(channel)
        try:
            with pytest.raises(grpc.aio.AioRpcError) as exc:
                await stub.PlaceCall(
                    partner_telephony_pb2.PlaceCallRequest(
                        talko_api_key="bad-key", to_number="919812345678", dedicated_did="917900000000"
                    ),
                    metadata=_md(),
                )
            assert exc.value.code() == grpc.StatusCode.UNAUTHENTICATED
        finally:
            await channel.close()
            await server.stop(grace=0)


class TestListDids:
    @pytest.mark.asyncio
    async def test_returns_dids_for_resolved_partner(self, servicer_client):
        stub, container = servicer_client
        resp = await stub.ListDids(
            partner_telephony_pb2.ListDidsRequest(talko_api_key="tkp_live_abc", limit=50),
            metadata=_md(),
        )
        assert len(resp.dids) == 1
        assert resp.dids[0].did_number == "919812345678"
        assert resp.dids[0].status == "mapped"
        _, kwargs = container.did_service.return_value.list_dids.call_args
        assert kwargs["partner_id"] == "p-1"
        assert kwargs["limit"] == 50

    @pytest.mark.asyncio
    async def test_defaults_limit_when_unset(self, servicer_client):
        stub, container = servicer_client
        await stub.ListDids(
            partner_telephony_pb2.ListDidsRequest(talko_api_key="tkp_live_abc"),
            metadata=_md(),
        )
        _, kwargs = container.did_service.return_value.list_dids.call_args
        assert kwargs["limit"] == 200


class TestListAiAgentDids:
    @pytest.mark.asyncio
    async def test_returns_dids_without_needing_an_api_key(self, servicer_client):
        stub, container = servicer_client
        resp = await stub.ListAiAgentDids(
            partner_telephony_pb2.ListAiAgentDidsRequest(partner_id="p-1"),
            metadata=_md(),
        )
        assert len(resp.dids) == 1
        assert resp.dids[0].did_number == "917965263087"
        assert resp.dids[0].partner_id == "p-1"
        container.did_service.return_value.list_ai_agent_dids.assert_awaited_once_with("p-1")


class TestGetCallByRef:
    @pytest.mark.asyncio
    async def test_unknown_ref_is_not_found(self, servicer_client):
        stub, _ = servicer_client
        resp = await stub.GetCallByRef(
            partner_telephony_pb2.GetCallByRefRequest(partner_id="p-1", external_ref="att-1"), metadata=_md()
        )
        assert resp.found is False and resp.finished is False

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("status", "finished"),
        [("answered", True), ("missed", True), ("initiated", False), ("in-progress", False), ("not connected", False)],
    )
    async def test_only_final_statuses_are_finished_and_the_lookup_is_partner_scoped(
        self, servicer_client, status, finished
    ):
        stub, container = servicer_client
        container.cdr_repository.return_value.find_cdr_by_external_ref.return_value = {
            "call_id": "c1",
            "call_status": status,
            "talk_time": 42,
            "total_call_duration": 50,
            "call_recording": "https://rec/x.mp3",
        }
        resp = await stub.GetCallByRef(
            partner_telephony_pb2.GetCallByRefRequest(partner_id="p-1", external_ref="att-1"), metadata=_md()
        )
        assert (resp.found, resp.finished, resp.call_status, resp.talk_time) == (True, finished, status, 42)
        assert resp.call_recording == "https://rec/x.mp3"
        container.cdr_repository.return_value.find_cdr_by_external_ref.assert_awaited_with("p-1", "att-1")

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("partner", "ref"), [("", "att-1"), ("p-1", ""), ("p-1", "bad ref!")])
    async def test_rejects_missing_partner_or_malformed_ref(self, servicer_client, partner, ref):
        stub, _ = servicer_client
        with pytest.raises(grpc.aio.AioRpcError) as exc:
            await stub.GetCallByRef(
                partner_telephony_pb2.GetCallByRefRequest(partner_id=partner, external_ref=ref), metadata=_md()
            )
        assert exc.value.code() == grpc.StatusCode.INVALID_ARGUMENT
