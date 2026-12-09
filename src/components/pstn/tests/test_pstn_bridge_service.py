import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.components.pstn.constants import TalkoCallDirection, TalkoPSTNProvider
from src.components.pstn.dto import TalkoCallContext
from src.components.pstn.providers.piopiy.handler import TalkoPiopiyCallChannel, TalkoPiopiyProvider
from src.components.pstn.services import TalkoPSTNBridgeService
from src.core.environment import TalkoENV


def make_service(**overrides):
    """Helper to instantiate TalkoPSTNBridgeService with default AsyncMock dependencies."""
    defaults = dict(
        did_repository=AsyncMock(),
        logger=MagicMock(),
        http_client=AsyncMock(),
        call_redis_helper=AsyncMock(),
        call_repository=AsyncMock(),
    )
    defaults.update(overrides)
    return TalkoPSTNBridgeService(**defaults), defaults


def make_ctx(**overrides):
    defaults = dict(
        provider=TalkoPSTNProvider.TATA_TELE,
        call_sid="call-sid-1",
        did_number="917965802977",
        caller_number="+918103492952",
        direction=TalkoCallDirection.OUTBOUND,
        partner_id=113,
    )
    defaults.update(overrides)
    return TalkoCallContext(**defaults)


class TestBackfillRealVendorCallId:
    """
    Covers the best-effort second pass that resolves Tata's real vendor
    call_id (not just ctx.call_sid) via live_calls and republishes it over
    the LiveKit data channel, for the auto-hangup tool to consume.
    """

    @pytest.mark.asyncio
    async def test_resolves_and_publishes_real_call_id(self):
        service, deps = make_service()
        deps["call_repository"].get_partner_config_by_partner_id = AsyncMock(
            return_value={"vendor_id": "vendor-1", "vendor_config_id": "config-1"}
        )
        deps["call_repository"].get_vendor_config = AsyncMock(return_value={"vendor_type": "tata_tele"})

        room = MagicMock()
        room.name = "call-abc"
        room.local_participant.publish_data = AsyncMock()

        ctx = make_ctx()

        mock_handler = AsyncMock()
        mock_handler.find_live_call_id = AsyncMock(return_value="CAXX-real-123")

        with patch(
            "src.components.pstn.services.TalkoTataTeleCallHandler",
            return_value=mock_handler,
        ):
            await service._backfill_real_vendor_call_id(ctx, room)

        mock_handler.find_live_call_id.assert_awaited_once_with(
            did_number="917965802977", customer_number="+918103492952"
        )
        room.local_participant.publish_data.assert_awaited_once()
        _, kwargs = room.local_participant.publish_data.call_args
        sent = json.loads(kwargs["payload"].decode("utf-8"))
        assert sent == {"type": "call_id", "call_id": "CAXX-real-123"}
        assert kwargs["reliable"] is True

    @pytest.mark.asyncio
    async def test_prefers_ai_vendor_config_id_over_vendor_config_id(self):
        service, deps = make_service()
        deps["call_repository"].get_partner_config_by_partner_id = AsyncMock(
            return_value={
                "vendor_id": "vendor-1",
                "vendor_config_id": "config-1",
                "ai_vendor_config_id": "ai-config-1",
            }
        )
        deps["call_repository"].get_vendor_config = AsyncMock(return_value={"vendor_type": "tata_tele"})

        room = MagicMock()
        room.local_participant.publish_data = AsyncMock()

        mock_handler = AsyncMock()
        mock_handler.find_live_call_id = AsyncMock(return_value="CAXX-real-123")

        with patch(
            "src.components.pstn.services.TalkoTataTeleCallHandler",
            return_value=mock_handler,
        ):
            await service._backfill_real_vendor_call_id(make_ctx(), room)

        deps["call_repository"].get_vendor_config.assert_awaited_once_with("vendor-1", "ai-config-1")

    @pytest.mark.asyncio
    async def test_no_partner_config_skips_publish(self):
        service, deps = make_service()
        deps["call_repository"].get_partner_config_by_partner_id = AsyncMock(return_value=None)
        room = MagicMock()
        room.local_participant.publish_data = AsyncMock()

        await service._backfill_real_vendor_call_id(make_ctx(), room)

        room.local_participant.publish_data.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_missing_vendor_ids_skips_publish(self):
        service, deps = make_service()
        deps["call_repository"].get_partner_config_by_partner_id = AsyncMock(
            return_value={"vendor_id": None, "vendor_config_id": "config-1"}
        )
        room = MagicMock()
        room.local_participant.publish_data = AsyncMock()

        await service._backfill_real_vendor_call_id(make_ctx(), room)

        room.local_participant.publish_data.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_no_vendor_config_skips_publish(self):
        service, deps = make_service()
        deps["call_repository"].get_partner_config_by_partner_id = AsyncMock(
            return_value={"vendor_id": "vendor-1", "vendor_config_id": "config-1"}
        )
        deps["call_repository"].get_vendor_config = AsyncMock(return_value=None)
        room = MagicMock()
        room.local_participant.publish_data = AsyncMock()

        await service._backfill_real_vendor_call_id(make_ctx(), room)

        room.local_participant.publish_data.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_unresolved_call_id_skips_publish(self):
        service, deps = make_service()
        deps["call_repository"].get_partner_config_by_partner_id = AsyncMock(
            return_value={"vendor_id": "vendor-1", "vendor_config_id": "config-1"}
        )
        deps["call_repository"].get_vendor_config = AsyncMock(return_value={"vendor_type": "tata_tele"})
        room = MagicMock()
        room.local_participant.publish_data = AsyncMock()

        mock_handler = AsyncMock()
        mock_handler.find_live_call_id = AsyncMock(return_value=None)

        with patch(
            "src.components.pstn.services.TalkoTataTeleCallHandler",
            return_value=mock_handler,
        ):
            await service._backfill_real_vendor_call_id(make_ctx(), room)

        room.local_participant.publish_data.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_unresolved_call_id_still_updates_cdr_via_ctx_call_sid(self):
        """The exact case hit live: find_live_call_id comes back empty (call
        already progressed past ringing, or the poll window missed it). The
        TalkoCDR must still get updated — using ctx.call_sid, itself a genuine
        Tata call identifier (parsed off the WS start event) — rather than
        being left with call_id="" forever just because this one poll missed."""
        service, deps = make_service()
        deps["call_repository"].get_partner_config_by_partner_id = AsyncMock(
            return_value={"vendor_id": "vendor-1", "vendor_config_id": "config-1"}
        )
        deps["call_repository"].get_vendor_config = AsyncMock(return_value={"vendor_type": "tata_tele"})
        deps["call_repository"].update_cdr = AsyncMock(return_value=True)

        room = MagicMock()
        room.local_participant.publish_data = AsyncMock()

        ctx = make_ctx(context_data={"cdr_id": "cdr-abc-123"})

        mock_handler = AsyncMock()
        mock_handler.find_live_call_id = AsyncMock(return_value=None)

        with patch(
            "src.components.pstn.services.TalkoTataTeleCallHandler",
            return_value=mock_handler,
        ):
            await service._backfill_real_vendor_call_id(ctx, room)

        room.local_participant.publish_data.assert_not_awaited()
        deps["call_repository"].update_cdr.assert_awaited_once_with("cdr-abc-123", {"call_id": ctx.call_sid})

    @pytest.mark.asyncio
    async def test_updates_original_cdr_when_cdr_id_present(self):
        """cdr_id rides along in ctx.context_data (see TalkoCallService's
        _pre_create_session Step 4 / initiate_call's pending_context_payload)
        — once the real call_id resolves, the original TalkoCDR row (inserted at
        initiate_call time with call_id="") must be updated in place so
        Tata's later webhook can match it via get_cdr_by_call_id_or_uuid."""
        service, deps = make_service()
        deps["call_repository"].get_partner_config_by_partner_id = AsyncMock(
            return_value={"vendor_id": "vendor-1", "vendor_config_id": "config-1"}
        )
        deps["call_repository"].get_vendor_config = AsyncMock(return_value={"vendor_type": "tata_tele"})
        deps["call_repository"].update_cdr = AsyncMock(return_value=True)

        room = MagicMock()
        room.local_participant.publish_data = AsyncMock()

        ctx = make_ctx(context_data={"cdr_id": "cdr-abc-123", "campaign_id": "7"})

        mock_handler = AsyncMock()
        mock_handler.find_live_call_id = AsyncMock(return_value="CAXX-real-123")

        with patch(
            "src.components.pstn.services.TalkoTataTeleCallHandler",
            return_value=mock_handler,
        ):
            await service._backfill_real_vendor_call_id(ctx, room)

        deps["call_repository"].update_cdr.assert_awaited_once_with("cdr-abc-123", {"call_id": "CAXX-real-123"})

    @pytest.mark.asyncio
    async def test_skips_cdr_update_when_no_cdr_id_in_context(self):
        service, deps = make_service()
        deps["call_repository"].get_partner_config_by_partner_id = AsyncMock(
            return_value={"vendor_id": "vendor-1", "vendor_config_id": "config-1"}
        )
        deps["call_repository"].get_vendor_config = AsyncMock(return_value={"vendor_type": "tata_tele"})
        deps["call_repository"].update_cdr = AsyncMock()

        room = MagicMock()
        room.local_participant.publish_data = AsyncMock()

        mock_handler = AsyncMock()
        mock_handler.find_live_call_id = AsyncMock(return_value="CAXX-real-123")

        with patch(
            "src.components.pstn.services.TalkoTataTeleCallHandler",
            return_value=mock_handler,
        ):
            await service._backfill_real_vendor_call_id(make_ctx(), room)

        deps["call_repository"].update_cdr.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_cdr_update_failure_is_swallowed(self):
        """Best-effort — a failed TalkoCDR update must not prevent the call_id
        publish from having already succeeded, nor raise."""
        service, deps = make_service()
        deps["call_repository"].get_partner_config_by_partner_id = AsyncMock(
            return_value={"vendor_id": "vendor-1", "vendor_config_id": "config-1"}
        )
        deps["call_repository"].get_vendor_config = AsyncMock(return_value={"vendor_type": "tata_tele"})
        deps["call_repository"].update_cdr = AsyncMock(side_effect=RuntimeError("mongo down"))

        room = MagicMock()
        room.local_participant.publish_data = AsyncMock()

        ctx = make_ctx(context_data={"cdr_id": "cdr-abc-123"})

        mock_handler = AsyncMock()
        mock_handler.find_live_call_id = AsyncMock(return_value="CAXX-real-123")

        with patch(
            "src.components.pstn.services.TalkoTataTeleCallHandler",
            return_value=mock_handler,
        ):
            await service._backfill_real_vendor_call_id(ctx, room)

        room.local_participant.publish_data.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_repository_exception_is_swallowed(self):
        service, deps = make_service()
        deps["call_repository"].get_partner_config_by_partner_id = AsyncMock(side_effect=RuntimeError("db down"))
        room = MagicMock()
        room.local_participant.publish_data = AsyncMock()

        # Must never raise — this is a best-effort background task.
        await service._backfill_real_vendor_call_id(make_ctx(), room)

        room.local_participant.publish_data.assert_not_awaited()


class TestCreateInboundPiopiyCdr:
    """A Piopiy inbound call lands on the standalone worker (bot()), which
    drives this bridge service directly — there is no TalkoCallService call
    in that path to create the TalkoCDR row, so this bridge service must do
    it itself, exactly once, inbound only."""

    @pytest.mark.asyncio
    async def test_creates_exactly_one_cdr_for_inbound(self):
        service, deps = make_service()
        deps["call_repository"].get_partner_config_by_partner_id = AsyncMock(
            return_value={"vendor_id": "vendor-piopiy-1"}
        )
        deps["call_repository"].insert_cdr = AsyncMock(return_value="cdr-123")

        ctx = make_ctx(
            provider=TalkoPSTNProvider.TATA_TELE,
            direction=TalkoCallDirection.INBOUND,
            call_sid="piopiy-call-1",
            vendor_config_id="vconfig-1",
        )

        result_ctx = await service._create_inbound_piopiy_cdr(ctx)

        deps["call_repository"].insert_cdr.assert_awaited_once()
        (cdr_dict,) = deps["call_repository"].insert_cdr.call_args[0]
        assert cdr_dict["action"] == "inbound"
        assert cdr_dict["call_id"] == "piopiy-call-1"
        assert cdr_dict["did_number"] == "917965802977"
        assert cdr_dict["customer"] == "+918103492952"
        from uuid import NAMESPACE_URL, uuid5

        assert cdr_dict["partner_id"] == str(uuid5(NAMESPACE_URL, "113"))
        assert cdr_dict["vendor_id"] == "vendor-piopiy-1"
        assert cdr_dict["vendor_config_id"] == "vconfig-1"
        assert result_ctx.context_data == {"cdr_id": "cdr-123"}

    @pytest.mark.asyncio
    async def test_rejects_outbound_direction(self):
        """Outbound Piopiy calls already get a TalkoCDR row from
        TalkoCallService.initiate_call — calling this for one would create
        a duplicate, exactly the dual-CDR bug holler-service already hit
        once."""
        service, deps = make_service()
        ctx = make_ctx(direction=TalkoCallDirection.OUTBOUND)

        with pytest.raises(ValueError, match="non-inbound"):
            await service._create_inbound_piopiy_cdr(ctx)

        deps["call_repository"].insert_cdr.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_vendor_id_resolution_failure_does_not_block_cdr_creation(self):
        service, deps = make_service()
        deps["call_repository"].get_partner_config_by_partner_id = AsyncMock(side_effect=RuntimeError("db down"))
        deps["call_repository"].insert_cdr = AsyncMock(return_value="cdr-123")

        ctx = make_ctx(direction=TalkoCallDirection.INBOUND, call_sid="piopiy-call-1")

        result_ctx = await service._create_inbound_piopiy_cdr(ctx)

        deps["call_repository"].insert_cdr.assert_awaited_once()
        (cdr_dict,) = deps["call_repository"].insert_cdr.call_args[0]
        assert cdr_dict["vendor_id"] is None
        assert result_ctx.context_data == {"cdr_id": "cdr-123"}

    @pytest.mark.asyncio
    async def test_preserves_existing_context_data(self):
        service, deps = make_service()
        deps["call_repository"].get_partner_config_by_partner_id = AsyncMock(return_value={})
        deps["call_repository"].insert_cdr = AsyncMock(return_value="cdr-123")

        ctx = make_ctx(
            direction=TalkoCallDirection.INBOUND,
            call_sid="piopiy-call-1",
            context_data={"voiceai_agent_id": "agent-xyz"},
        )

        result_ctx = await service._create_inbound_piopiy_cdr(ctx)

        assert result_ctx.context_data == {"voiceai_agent_id": "agent-xyz", "cdr_id": "cdr-123"}


class TestFinalizePiopiyCdr:
    """Covers finishing a Piopiy call's TalkoCDR row — shared by both
    directions, since only the row's creation (not its finalization) is
    inbound-only."""

    @pytest.mark.asyncio
    async def test_updates_cdr_with_outcome(self):
        service, deps = make_service()
        deps["call_repository"].update_cdr = AsyncMock(return_value=True)

        ctx = make_ctx(context_data={"cdr_id": "cdr-123"})

        await service._finalize_piopiy_cdr(ctx, hangup_by="caller", call_status="answered", total_call_duration=42)

        deps["call_repository"].update_cdr.assert_awaited_once()
        cdr_id, updates = deps["call_repository"].update_cdr.call_args[0]
        assert cdr_id == "cdr-123"
        assert updates["hangup_by"] == "caller"
        assert updates["call_status"] == "answered"
        assert updates["total_call_duration"] == 42
        assert updates["talk_time"] == 42

    @pytest.mark.asyncio
    async def test_missing_cdr_id_is_skipped_not_raised(self):
        service, deps = make_service()
        ctx = make_ctx(context_data={})

        await service._finalize_piopiy_cdr(ctx, hangup_by="caller")

        deps["call_repository"].update_cdr.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_repository_failure_is_swallowed(self):
        service, deps = make_service()
        deps["call_repository"].update_cdr = AsyncMock(side_effect=RuntimeError("db down"))
        ctx = make_ctx(context_data={"cdr_id": "cdr-123"})

        # Must never raise — this runs at call teardown.
        await service._finalize_piopiy_cdr(ctx, hangup_by="agent")


class TestHandleCallPiopiyEndToEnd:
    """Validates the whole DID-resolution -> voiceai-routing -> relay-
    invocation chain for a LiveKit-backed Piopiy call, with zero network /
    LiveKit-cloud / Piopiy-account dependency — handle_call() is the same
    generic orchestration Tata already drives, fed here by
    TalkoPiopiyProvider + TalkoPiopiyCallChannel instead of a WS loop."""

    @pytest.mark.asyncio
    async def test_inbound_start_event_reaches_voiceai_relay(self):
        service, deps = make_service()
        provider = TalkoPiopiyProvider()
        channel = TalkoPiopiyCallChannel()

        resolved_ctx = make_ctx(
            provider=TalkoPSTNProvider.PIOPIY,
            call_sid="piopiy-call-1",
            did_number="917965802977",
            caller_number="+918103492952",
            direction=TalkoCallDirection.INBOUND,
            partner_id=113,
        )
        resolved_ctx.voiceai_agent_id = "agent-xyz"

        start_event = {
            "event": "start",
            "start": {
                "call_id": "piopiy-call-1",
                "direction": "inbound",
                "from_number": "+918103492952",
                "to_number": "917965802977",
            },
        }
        channel._queue.put_nowait(json.dumps(start_event))

        with (
            patch.object(TalkoENV, "VOICEAI_WS_BASE_URL", "wss://voiceai.test"),
            patch.object(TalkoENV, "VOICEAI_API_KEY", "test-key"),
            patch.object(service, "_resolve_did", AsyncMock(return_value=resolved_ctx)),
            patch.object(service, "_run_voiceai_relay", AsyncMock()) as mock_relay,
        ):
            await service.handle_call(channel, provider, channel.events())

        mock_relay.assert_awaited_once()
        args, _ = mock_relay.call_args
        called_ws, called_provider, called_ctx, called_event, called_raw_events, called_agent_id = args
        assert called_ws is channel
        assert called_provider is provider
        assert called_ctx.call_sid == "piopiy-call-1"
        assert called_ctx.did_number == "917965802977"
        assert called_ctx.caller_number == "+918103492952"
        assert called_ctx.direction == TalkoCallDirection.INBOUND
        assert called_agent_id == "agent-xyz"
        assert called_event == start_event
