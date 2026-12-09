import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.components.pstn.providers.piopiy import worker


def _make_mapping(vendor_agent_id, vendor_config_id):
    return {"vendor_agent_id": vendor_agent_id, "vendor_config_id": vendor_config_id}


def _make_config(config_id, token=None, api_url=None):
    auth_credentials = {}
    if token is not None:
        auth_credentials["token"] = token
    call_api = {"auth_credentials": auth_credentials}
    if api_url is not None:
        call_api["api_url"] = api_url
    return {"_id": config_id, "generic_url_handler": {"call_api": call_api}}


@pytest.mark.asyncio
class TestLoadPiopiyAccounts:
    """agent_id lives per-DID (vendor_agent_id), not on vendor_config -- a
    worker process can serve multiple Piopiy agents at once, including
    several sharing one account's token/api_url."""

    async def test_returns_agent_id_token_and_default_api_url(self):
        did_repository = MagicMock()
        did_repository.get_active_vendor_agent_mappings = AsyncMock(
            return_value=[_make_mapping("agent-1", "config-1"), _make_mapping("agent-2", "config-1")]
        )
        vendor_config_repo = MagicMock()
        vendor_config_repo.find_config_by_id = AsyncMock(return_value=_make_config("config-1", token="shared-token"))
        container = MagicMock()
        container.did_repositories = MagicMock(return_value=did_repository)
        container.vendor_config_repo = MagicMock(return_value=vendor_config_repo)

        with patch.object(worker, "_get_container", return_value=container):
            accounts = await worker._load_piopiy_accounts()

        assert accounts == [
            {"agent_id": "agent-1", "token": "shared-token", "api_url": worker._DEFAULT_API_URL},
            {"agent_id": "agent-2", "token": "shared-token", "api_url": worker._DEFAULT_API_URL},
        ]
        did_repository.get_active_vendor_agent_mappings.assert_awaited_once_with("piopiy")

    async def test_api_url_override_is_read_as_sibling_of_auth_credentials(self):
        did_repository = MagicMock()
        did_repository.get_active_vendor_agent_mappings = AsyncMock(return_value=[_make_mapping("agent-1", "config-1")])
        vendor_config_repo = MagicMock()
        vendor_config_repo.find_config_by_id = AsyncMock(
            return_value=_make_config("config-1", token="token-1", api_url="https://private.example/v3")
        )
        container = MagicMock()
        container.did_repositories = MagicMock(return_value=did_repository)
        container.vendor_config_repo = MagicMock(return_value=vendor_config_repo)

        with patch.object(worker, "_get_container", return_value=container):
            accounts = await worker._load_piopiy_accounts()

        assert accounts == [{"agent_id": "agent-1", "token": "token-1", "api_url": "https://private.example/v3"}]

    async def test_skips_mappings_missing_token(self):
        did_repository = MagicMock()
        did_repository.get_active_vendor_agent_mappings = AsyncMock(
            return_value=[_make_mapping("agent-1", "config-1"), _make_mapping("agent-2", "config-2")]
        )
        vendor_config_repo = MagicMock()
        vendor_config_repo.find_config_by_id = AsyncMock(
            side_effect=lambda config_id: {
                "config-1": _make_config("config-1", token="token-1"),
                "config-2": _make_config("config-2", token=None),
            }[config_id]
        )
        container = MagicMock()
        container.did_repositories = MagicMock(return_value=did_repository)
        container.vendor_config_repo = MagicMock(return_value=vendor_config_repo)

        with patch.object(worker, "_get_container", return_value=container):
            accounts = await worker._load_piopiy_accounts()

        assert accounts == [{"agent_id": "agent-1", "token": "token-1", "api_url": worker._DEFAULT_API_URL}]

    async def test_no_mappings_returns_empty_list(self):
        did_repository = MagicMock()
        did_repository.get_active_vendor_agent_mappings = AsyncMock(return_value=[])
        container = MagicMock()
        container.did_repositories = MagicMock(return_value=did_repository)
        container.vendor_config_repo = MagicMock()

        with patch.object(worker, "_get_container", return_value=container):
            accounts = await worker._load_piopiy_accounts()

        assert accounts == []


@pytest.mark.asyncio
class TestAsyncMain:
    async def test_raises_when_no_accounts_configured(self):
        with patch.object(worker, "_load_piopiy_accounts", new=AsyncMock(return_value=[])):
            with pytest.raises(RuntimeError):
                await worker._async_main()

    async def test_registers_one_runner_per_account_with_correct_credentials(self):
        worker._AGENT_CREDENTIALS.clear()
        accounts = [
            {"agent_id": "agent-1", "token": "token-1", "api_url": "url-1"},
            {"agent_id": "agent-2", "token": "token-2", "api_url": "url-2"},
        ]

        with (
            patch.object(worker, "_load_piopiy_accounts", new=AsyncMock(return_value=accounts)),
            patch.object(worker, "PiopiyRunner") as mock_runner_cls,
            patch("asyncio.gather", new=AsyncMock()) as mock_gather,
        ):
            mock_runner_cls.side_effect = lambda **kwargs: MagicMock(serve=MagicMock(return_value="serve-coro"), **kwargs)
            await worker._async_main()

        assert mock_runner_cls.call_count == 2
        called_agent_ids = {call.kwargs["agent_id"] for call in mock_runner_cls.call_args_list}
        assert called_agent_ids == {"agent-1", "agent-2"}
        assert worker._AGENT_CREDENTIALS == {
            "agent-1": {"token": "token-1", "api_url": "url-1"},
            "agent-2": {"token": "token-2", "api_url": "url-2"},
        }
        mock_gather.assert_awaited_once()


def _make_call(direction, from_number, to_number, agent_id="agent-1", call_id="call-1"):
    return MagicMock(direction=direction, from_number=from_number, to_number=to_number, agent_id=agent_id, call_id=call_id, variables={})


@pytest.mark.asyncio
class TestBotDidResolution:
    """Using _resolve_did raising as the test seam: bot() returns right
    after logging, before touching any pipeline/transport machinery, so
    this doesn't need to mock Pipeline/PipelineTask/PipelineRunner at all."""

    async def _run_and_capture_ctx(self, call):
        bridge_service = MagicMock()
        captured = {}

        async def _resolve_did(ctx):
            captured["ctx"] = ctx
            raise ValueError("DID not found (test seam)")

        bridge_service._resolve_did = _resolve_did
        container = MagicMock()
        container.pstn_bridge_service = MagicMock(return_value=bridge_service)

        with patch.object(worker, "_get_container", return_value=container):
            await worker.bot(transport=MagicMock(), call=call)

        return captured["ctx"]

    async def test_outbound_swaps_did_and_caller(self):
        call = _make_call("outbound", from_number="917948568679", to_number="918103492952")
        ctx = await self._run_and_capture_ctx(call)
        assert ctx.did_number == "917948568679"
        assert ctx.caller_number == "918103492952"

    async def test_inbound_keeps_did_and_caller(self):
        call = _make_call("inbound", from_number="918103492952", to_number="917948568679")
        ctx = await self._run_and_capture_ctx(call)
        assert ctx.did_number == "917948568679"
        assert ctx.caller_number == "918103492952"


@pytest.mark.asyncio
class TestBotNoVoiceaiAgent:
    """A DID that _resolve_did happily resolved but never set a
    voiceai_agent_id on (not a Piopiy-eligible DID) must be declined
    cleanly -- no CDR, no pipeline, no PiopiyCallControl."""

    async def test_declines_without_creating_cdr_or_control(self):
        call = _make_call("inbound", from_number="918103492952", to_number="917948568679")
        bridge_service = MagicMock()

        async def _resolve_did(ctx):
            return ctx  # ctx.voiceai_agent_id stays None

        bridge_service._resolve_did = _resolve_did
        bridge_service._create_inbound_piopiy_cdr = AsyncMock()
        container = MagicMock()
        container.pstn_bridge_service = MagicMock(return_value=bridge_service)

        with patch.object(worker, "_get_container", return_value=container):
            await worker.bot(transport=MagicMock(), call=call)

        bridge_service._create_inbound_piopiy_cdr.assert_not_called()


@pytest.mark.asyncio
class TestBotCdrCreation:
    """Dual-CDR avoidance: inbound creates one via _create_inbound_piopiy_cdr;
    outbound never does (it already has one from CallService.initiate_call).
    Using PiopiyCallControl raising as the seam to stop bot() right after
    the inbound/outbound branch, before any pipeline/transport machinery."""

    async def _run_until_control(self, call, bridge_service):
        container = MagicMock()
        container.pstn_bridge_service = MagicMock(return_value=bridge_service)

        with (
            patch.object(worker, "_get_container", return_value=container),
            patch.object(worker, "PiopiyCallControl", side_effect=ValueError("stop here (test seam)")),
        ):
            with pytest.raises(ValueError):
                await worker.bot(transport=MagicMock(), call=call)

    async def test_inbound_creates_exactly_one_cdr(self):
        call = _make_call("inbound", from_number="918103492952", to_number="917948568679")
        bridge_service = MagicMock()

        async def _resolve_did(ctx):
            ctx.voiceai_agent_id = "agent-xyz"
            return ctx

        bridge_service._resolve_did = _resolve_did
        bridge_service._create_inbound_piopiy_cdr = AsyncMock()

        await self._run_until_control(call, bridge_service)

        bridge_service._create_inbound_piopiy_cdr.assert_awaited_once()

    async def test_outbound_never_creates_a_cdr(self):
        call = _make_call("outbound", from_number="917948568679", to_number="918103492952")
        bridge_service = MagicMock()

        async def _resolve_did(ctx):
            ctx.voiceai_agent_id = "agent-xyz"
            return ctx

        bridge_service._resolve_did = _resolve_did
        bridge_service._create_inbound_piopiy_cdr = AsyncMock()

        await self._run_until_control(call, bridge_service)

        bridge_service._create_inbound_piopiy_cdr.assert_not_called()


class TestBuildStartEvent:
    def test_defaults_to_number_for_context_lookup(self):
        call = _make_call("inbound", from_number="918103492952", to_number="917948568679")
        event = worker._build_start_event(call)
        assert event["start"]["to"] == "917948568679"

    def test_override_to_for_context_lookup(self):
        call = _make_call("outbound", from_number="917948568679", to_number="08889560593")
        event = worker._build_start_event(call, to_for_context_lookup="918889560593")
        assert event["start"]["to"] == "918889560593"
        # Original Piopiy fields untouched, for TalkoPiopiyProvider.parse_start_event.
        assert event["start"]["to_number"] == "08889560593"

    def test_includes_stream_sid_for_voiceai_talko_input_handler(self):
        """voiceai's TalkoInputHandler.call_start() looks for stream_sid/
        streamSid specifically -- without it, it warns and leaves its own
        stream_sid None, starving the call after a 10s timeout."""
        call = _make_call("inbound", from_number="918103492952", to_number="917948568679", call_id="piopiy-call-9")
        event = worker._build_start_event(call)
        assert event["start"]["stream_sid"] == "piopiy-call-9"


@pytest.mark.asyncio
class TestWaitForAnswerAndRefreshContext:
    async def test_inbound_no_gating_returns_true_immediately(self):
        bridge_service = MagicMock()
        bridge_service._attach_pending_context = AsyncMock()

        ready = await worker._wait_for_answer_and_refresh_context(bridge_service, MagicMock(), {}, None, "call-1")

        assert ready is True
        bridge_service._attach_pending_context.assert_not_called()

    async def test_outbound_never_answered_times_out(self):
        bridge_service = MagicMock()
        bridge_service._attach_pending_context = AsyncMock()
        answered = asyncio.Event()  # never set

        with patch.object(worker, "ANSWER_TIMEOUT_GRACE_SEC", 0), patch.object(worker.TalkoENV, "PIOPIY_RING_TIMEOUT_SEC", 0):
            ready = await worker._wait_for_answer_and_refresh_context(bridge_service, MagicMock(), {}, answered, "call-1")

        assert ready is False
        bridge_service._attach_pending_context.assert_not_called()

    async def test_answered_found_on_first_fetch_no_retry(self):
        bridge_service = MagicMock()
        attached_ctx = MagicMock(pending_context_found=True)
        bridge_service._attach_pending_context = AsyncMock(return_value=attached_ctx)
        answered = asyncio.Event()
        answered.set()

        ready = await worker._wait_for_answer_and_refresh_context(bridge_service, MagicMock(), {}, answered, "call-1")

        assert ready is True
        bridge_service._attach_pending_context.assert_awaited_once()

    async def test_answered_not_found_retries_once_after_delay(self):
        bridge_service = MagicMock()
        not_found = MagicMock(pending_context_found=False)
        bridge_service._attach_pending_context = AsyncMock(return_value=not_found)
        answered = asyncio.Event()
        answered.set()

        with patch.object(worker, "ANSWER_CONTEXT_REFRESH_TIMEOUT_SEC", 0):
            ready = await worker._wait_for_answer_and_refresh_context(bridge_service, MagicMock(), {}, answered, "call-1")

        assert ready is True
        assert bridge_service._attach_pending_context.await_count == 2

    async def test_attach_failure_is_non_fatal(self):
        bridge_service = MagicMock()
        bridge_service._attach_pending_context = AsyncMock(side_effect=RuntimeError("redis down"))
        answered = asyncio.Event()
        answered.set()

        ready = await worker._wait_for_answer_and_refresh_context(bridge_service, MagicMock(), {}, answered, "call-1")

        assert ready is True


class TestWatchForAnswer:
    """Answer = callee joined with sip.callStatus active (or no SIP attrs)."""

    @staticmethod
    def _transport(status):
        handlers = {}
        room_handlers = {}
        transport = MagicMock()

        def event_handler(name):
            def deco(fn):
                handlers[name] = fn
                return fn

            return deco

        def room_on(name):
            def deco(fn):
                room_handlers[name] = fn
                return fn

            return deco

        transport.event_handler = event_handler
        participant = MagicMock()
        participant.identity = "sip_callee"
        participant.attributes = {} if status is None else {"sip.callStatus": status}
        transport._client.room.remote_participants = {"sip_callee": participant}
        transport._client.room.on = room_on
        return transport, handlers, room_handlers, participant

    @pytest.mark.asyncio
    async def test_join_with_active_status_is_answer(self):
        transport, handlers, _, _ = self._transport("active")
        answered = worker._watch_for_answer(transport, MagicMock())
        await handlers["on_first_participant_joined"](transport, "sip_callee")
        assert answered.is_set()

    @pytest.mark.asyncio
    async def test_join_while_dialing_waits_for_active(self):
        transport, handlers, room_handlers, participant = self._transport("dialing")
        answered = worker._watch_for_answer(transport, MagicMock())
        await handlers["on_first_participant_joined"](transport, "sip_callee")
        assert not answered.is_set()
        participant.attributes = {"sip.callStatus": "active"}
        room_handlers["participant_attributes_changed"]({"sip.callStatus": "active"}, participant)
        assert answered.is_set()

    @pytest.mark.asyncio
    async def test_join_without_sip_attributes_is_answer(self):
        transport, handlers, _, _ = self._transport(None)
        answered = worker._watch_for_answer(transport, MagicMock())
        await handlers["on_first_participant_joined"](transport, "sip_callee")
        assert answered.is_set()
