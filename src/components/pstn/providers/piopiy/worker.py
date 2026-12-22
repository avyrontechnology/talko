"""Piopiy (TeleCMI) worker entrypoint.

Registers this process outbound with Piopiy -- once per configured Piopiy
account, not once for the whole process -- and bridges each dispatched
call's audio into voiceai's existing, battle-tested TalkoVoiceaiRelay via
TalkoPiopiyProvider + TalkoPiopiyCallChannel (see handler.py's own
docstring for why that's a Pipecat FrameProcessor rather than a raw
LiveKit room connection). This file is just wiring: discover which Piopiy
accounts are configured (vendor_config documents under a vendor whose
vendor_type is TalkoVendorType.PIOPIY), resolve which (partner_id,
voiceai_agent_id) a dispatched call's DID belongs to (the exact same DID
lookup Tata's own inbound path already uses --
TalkoPSTNBridgeService._resolve_did), build the minimal transport-only
Pipecat pipeline, and run it. No AI logic, no STT/TTS/LLM, lives here.

Credentials come from vendor_config, not environment variables: a single
global token can't represent more than one Piopiy account, and partners
are expected to each have their own account over time. One process
registers a separate PiopiyRunner per account found at startup (confirmed
supported -- PiopiyRunner.serve() is an awaitable form of its own blocking
run(), so this is just asyncio.gather over N runners, not N processes).
Adding a new account takes effect on the next restart, same as any other
config change this worker reads once at startup.

Mirrors holler-service's own src/components/pstn/providers/piopiy/
worker.py structure (same account-loading, same answer-gating /
context-refresh / dual-CDR-avoidance bugs deliberately replicated, not
re-derived) -- the one deliberate difference is what bridges the call's
audio: holler opens a bespoke WS to makun-ai from inside a Pipecat
FrameProcessor; this worker drives TalkoPSTNBridgeService's existing
_resolve_did / _attach_pending_context / _create_inbound_piopiy_cdr /
_run_voiceai_relay / _finalize_piopiy_cdr directly, never through
handle_call()'s generic WS-event dispatch loop (that loop's own
hardcoded Tata-shaped reads are only exercised by Phase 4's end-to-end
test, not by a real call).
"""

import asyncio
import inspect
import logging
import os
import time
from typing import Any

from loguru import logger
from pipecat.frames.frames import EndFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.frame_processor import FrameDirection
from pipecat.transports.livekit.transport import LiveKitParams
from pipecat_piopiy import PiopiyCall, PiopiyCallControl, PiopiyRunner

from src.components.pstn.providers.piopiy.handler import TalkoPiopiyCallChannel, TalkoPiopiyProvider
from src.components.pstn.providers.piopiy.heartbeat import beat_forever
from src.core.environment import TalkoENV
from src.utils.enums import TalkoVendorType
from src.utils.phone_number_utils import normalize_phone_number

SAMPLE_RATE = 8000

_container = None

_DEFAULT_API_URL = "https://rest.piopiy.com/v3"

# agent_id -> {"token": ..., "api_url": ...} for this account, resolved
# once at startup from vendor_config (see _load_piopiy_accounts) and read
# by bot() for every call that agent_id dispatches -- there is no single
# global credential once more than one Piopiy account is configured.
_AGENT_CREDENTIALS: dict[str, dict[str, str]] = {}


def _get_container():
    """Lazy singleton, built once at process startup (see main()'s
    pre-warm call) — not on the first call. Same rationale as the
    service's own worker: the `src.core.container` import pulls in the
    whole service graph and must not eat into Piopiy's tight room-join
    deadline.
    """
    global _container
    if _container is None:
        from src.core.container import TalkoContainer

        _container = TalkoContainer()
    return _container


async def _await_if_needed(value):
    if inspect.isawaitable(value):
        return await value
    return value


# Extra wait past Piopiy's own ring timeout before giving up on an answer.
ANSWER_TIMEOUT_GRACE_SEC = 10.0
# How long to poll Redis once more for the post-dial context when the
# first fetch (right after answer) comes back empty.
ANSWER_CONTEXT_REFRESH_TIMEOUT_SEC = 1.5
# LiveKit SIP participant attribute: "dialing"/"ringing" until the callee
# picks up, then "active".
SIP_CALL_STATUS_ATTR = "sip.callStatus"
_SIP_ANSWERED_STATUSES = {"active"}


def _sip_call_status(transport, participant_id: str) -> str | None:
    """sip.callStatus of a remote participant, or None when unknown."""
    try:
        room = transport._client.room
        participant = room.remote_participants.get(participant_id)
        if participant is None:
            for candidate in room.remote_participants.values():
                if candidate.identity == participant_id:
                    participant = candidate
                    break
        if participant is None:
            return None
        return (participant.attributes or {}).get(SIP_CALL_STATUS_ATTR)
    except Exception:
        return None


def _watch_for_answer(transport, call: PiopiyCall) -> asyncio.Event:
    """Event set once the dialed party has actually answered.

    Answered = the first remote participant joined AND its sip.callStatus
    is "active" (or absent -- a participant without SIP attributes only
    joins once media flows). If it joins while still dialing/ringing, waits
    for the attribute to flip to "active".
    """
    answered = asyncio.Event()

    def _mark(participant_id: str, status: str | None, how: str) -> None:
        if answered.is_set():
            return
        logger.info(
            "[PiopiyBridge] callee answered via={} participant={} sip_status={} "
            "room={}".format(how, participant_id, status, call.room_name)
        )
        answered.set()

    def _on_attributes_changed(changed, participant) -> None:
        status = (getattr(participant, "attributes", None) or {}).get(SIP_CALL_STATUS_ATTR)
        if status in _SIP_ANSWERED_STATUSES:
            _mark(getattr(participant, "identity", "?"), status, "attributes")

    @transport.event_handler("on_first_participant_joined")
    async def _on_callee_joined(_transport, participant_id):
        status = _sip_call_status(transport, participant_id)
        logger.info(
            "[PiopiyBridge] callee joined participant={} sip_status={} room={}".format(
                participant_id, status, call.room_name
            )
        )
        if status is None or status in _SIP_ANSWERED_STATUSES:
            _mark(participant_id, status, "join")
            return
        try:
            transport._client.room.on("participant_attributes_changed")(_on_attributes_changed)
        except Exception as e:
            # Can't watch the status -- fall back to treating join as answer
            # rather than never connecting.
            logger.warning(
                "[PiopiyBridge] cannot watch sip.callStatus ({!r}) -- treating join as answered".format(e)
            )
            _mark(participant_id, status, "join-fallback")

    return answered


def _build_start_event(call: PiopiyCall, to_for_context_lookup: str | None = None) -> dict[str, Any]:
    """The Tata-shaped 'start' event TalkoPiopiyProvider.parse_start_event
    and TalkoPSTNBridgeService._attach_pending_context both read -- see
    TalkoPiopiyProvider's own docstring for the field contract this
    worker owns. The Tata-style "to" key exists purely for
    _attach_pending_context's hardcoded ``event["start"]["to"]`` read; it
    must already be normalized exactly like TalkoCallService.initiate_call
    normalized it when it wrote the Redis key (normalize_phone_number(...,
    with_plus=False)) -- that method only does a bare `.lstrip("+")` on
    its way in, so passing anything less than fully normalized here would
    silently miss the Redis lookup, the exact bug holler's own worker had
    to fix once.
    """
    return {
        "event": "start",
        "start": {
            "call_id": call.call_id,
            # Piopiy has no separate stream identifier distinct from the
            # call -- reuse call_id. voiceai's TalkoInputHandler.call_start()
            # looks for stream_sid/streamSid specifically; without this key
            # it warns ("got start without stream id") and leaves its own
            # stream_sid None, which starves the call after its 10s timeout.
            "stream_sid": call.call_id,
            "agent_id": call.agent_id,
            "direction": call.direction,
            "from_number": call.from_number,
            "to_number": call.to_number,
            "to": to_for_context_lookup if to_for_context_lookup is not None else call.to_number,
        },
    }


async def _wait_for_answer_and_refresh_context(
    bridge_service,
    ctx,
    event: dict[str, Any],
    answered: asyncio.Event | None,
    call_id: str,
) -> bool:
    """Gate the voiceai relay on answer for outbound calls, then refresh
    ctx.context_data from Redis -- Piopiy reserves the worker and joins
    the room BEFORE dialing, so starting the relay (and so the AI
    greeting) immediately would play it into a ringing phone (same bug
    holler's own worker had to fix once).

    Returns True once ready to start the relay (answered, or no gating
    needed for an inbound call where `answered` is None), False if the
    callee never answered in time -- the caller should not start the relay.
    """
    if answered is None:
        return True
    try:
        await asyncio.wait_for(
            answered.wait(),
            timeout=float(TalkoENV.PIOPIY_RING_TIMEOUT_SEC) + ANSWER_TIMEOUT_GRACE_SEC,
        )
    except TimeoutError:
        logger.warning(
            "[PiopiyBridge] callee never answered within timeout -- not starting voiceai relay call={}".format(
                call_id
            )
        )
        return False
    try:
        ctx_after = await bridge_service._attach_pending_context(ctx, event)
        if not ctx_after.pending_context_found:
            await asyncio.sleep(ANSWER_CONTEXT_REFRESH_TIMEOUT_SEC)
            await bridge_service._attach_pending_context(ctx, event)
    except Exception as e:
        logger.warning(f"[PiopiyBridge] context refresh failed (non-fatal) call={call_id} error={e!r}")
    return True


async def bot(transport, call: PiopiyCall) -> None:
    container = _get_container()
    bridge_service = await _await_if_needed(container.pstn_bridge_service())
    provider = TalkoPiopiyProvider()

    is_outbound = call.direction == "outbound"
    event = _build_start_event(call)
    ctx = await provider.parse_start_event(event)

    logger.info(
        "[PiopiyBridge] call={} agent_id={} direction={} from={} to={}".format(
            call.call_id, call.agent_id, call.direction, call.from_number, call.to_number
        )
    )

    try:
        ctx = await bridge_service._resolve_did(ctx)
    except Exception as e:
        # No active DID mapping for this number — reject cleanly rather
        # than joining a room we have nothing to bridge. The job handler
        # (piopiy_agent) treats a bot() that returns without ever
        # accepting as a clean decline, per its own documented behavior.
        logger.error(
            "[PiopiyBridge] DID resolution failed call={} did={} error={!r}".format(
                call.call_id, ctx.did_number, e
            )
        )
        return

    if not ctx.voiceai_agent_id:
        # Piopiy DIDs are voiceai-routed only — a DID that resolved to a
        # non-voiceai agent has nothing for this worker to bridge to.
        logger.error(
            "[PiopiyBridge] DID {} has no voiceai agent mapped call={} -- declining".format(
                ctx.did_number, call.call_id
            )
        )
        return

    if is_outbound:
        # CallService.initiate_call already stored the real context_data
        # in Redis keyed by the customer number it normalized with
        # normalize_phone_number(with_plus=False) -- match that exact
        # normalization here, not the simpler .lstrip("+")
        # _attach_pending_context itself applies, or the Redis key won't
        # match (same bug holler's own worker had to fix once).
        #
        # NOT fetched here, before the pipeline starts: Piopiy reserves
        # this worker and dials only once the job is accepted (on
        # transport connect), and for standalone/campaign calls the
        # context is written only AFTER initiate_call's make_call POST
        # returns -- i.e. after that accept. It's fetched in
        # _connect_when_answered below, once the callee has answered, when
        # it is reliably in Redis.
        normalized_to = normalize_phone_number(call.to_number or "", with_plus=False)
        event = _build_start_event(call, to_for_context_lookup=normalized_to)
    else:
        # Outbound calls already get a TalkoCDR at placement time via the
        # traditional call_management "initiate call" flow
        # (TalkoCallService.initiate_call) -- creating one here too would
        # just duplicate it. Guarded to inbound only, exactly as Phase 3's
        # _create_inbound_piopiy_cdr itself requires.
        await bridge_service._create_inbound_piopiy_cdr(ctx)

    credentials = _AGENT_CREDENTIALS.get(call.agent_id, {})
    token = credentials.get("token")
    api_url = credentials.get("api_url", _DEFAULT_API_URL)
    if not token:
        # Can't happen for a call this process actually registered to
        # receive -- every agent_id we're dispatched for was one we just
        # registered with its own token moments ago in main(). Guarding
        # anyway rather than letting PiopiyCallControl raise ValueError
        # deeper in, with a less useful call_id-less message.
        logger.error(
            "[PiopiyBridge] no token resolved for agent_id={} call={} -- "
            "hangup control will be unavailable this call".format(call.agent_id, call.call_id)
        )
    control = PiopiyCallControl(call, token=token, api_url=api_url)

    channel = TalkoPiopiyCallChannel()

    answered: asyncio.Event | None = None
    if is_outbound:
        # Piopiy reserves the worker and puts it in the room BEFORE
        # dialing, so the pipeline starts while the callee's phone is
        # still ringing. Hold the voiceai relay (and so the greeting)
        # until they actually pick up.
        answered = _watch_for_answer(transport, call)

    # Tracks when the relay actually started talking (for the CDR's
    # duration/call_status) and which side ended the call (for hangup_by)
    # — defaults to "agent" (the relay/voiceai ending first, the common
    # case) and flips to "caller" only when the room tells us the caller
    # left first.
    call_end: dict[str, Any] = {"hangup_by": "agent", "relay_started_at": None}

    async def run_relay() -> None:
        ready = await _wait_for_answer_and_refresh_context(bridge_service, ctx, event, answered, call.call_id)
        if not ready:
            return
        call_end["relay_started_at"] = time.time()
        try:
            await bridge_service._run_voiceai_relay(
                channel, provider, ctx, event, channel.events(), str(ctx.voiceai_agent_id)
            )
        finally:
            await channel.push_frame(EndFrame(), FrameDirection.DOWNSTREAM)

    pipeline = Pipeline([transport.input(), channel, transport.output()])
    task = PipelineTask(
        pipeline,
        params=PipelineParams(audio_in_sample_rate=SAMPLE_RATE, audio_out_sample_rate=SAMPLE_RATE),
    )

    @transport.event_handler("on_participant_left")
    async def _on_caller_left(_transport, participant_id, reason):
        call_end["hangup_by"] = "caller"
        await task.cancel()

    relay_task = asyncio.create_task(run_relay(), name=f"piopiy_relay_{call.call_id}")

    try:
        await PipelineRunner(handle_sigint=False).run(task)
    finally:
        if not relay_task.done():
            relay_task.cancel()
            try:
                await relay_task
            except asyncio.CancelledError:
                pass
        # Deterministic end state regardless of which side ended the call
        # (caller hangup, relay-initiated hangup, or a never-answered
        # outbound call) — confirmed idempotent in holler's own usage:
        # hanging up an already-ended Piopiy call is a documented no-op.
        try:
            await control.hangup(reason="call_ended")
        except Exception:
            pass
        await control.close()
        relay_started_at = call_end["relay_started_at"]
        duration = int(time.time() - relay_started_at) if relay_started_at else 0
        await bridge_service._finalize_piopiy_cdr(
            ctx,
            hangup_by=call_end["hangup_by"],
            call_status="answered" if relay_started_at else "no_answer",
            total_call_duration=duration,
        )


async def _load_piopiy_accounts() -> list[dict[str, Any]]:
    """Every distinct Piopiy agent this worker should register, as
    (agent_id, token) pairs.

    agent_id lives per-DID (TalkoPhoneNumberManagement.vendor_agent_id),
    not on vendor_config -- a vendor_config is one Piopiy *account* (its
    Bearer token), and one account can have several agents, each tied to
    whichever DID(s) are mapped to it on Piopiy's own dashboard. Two DIDs
    may share one agent_id; TalkoDidRepository.get_active_vendor_agent_mappings
    already dedupes by vendor_agent_id, so this just resolves each
    distinct one's token from its vendor_config.
    """
    container = _get_container()
    did_repository = await _await_if_needed(container.did_repositories())
    vendor_config_repo = await _await_if_needed(container.vendor_config_repo())

    mappings = await did_repository.get_active_vendor_agent_mappings(TalkoVendorType.PIOPIY.value)

    accounts: list[dict[str, Any]] = []
    for mapping in mappings:
        agent_id = mapping.get("vendor_agent_id")
        vendor_config_id = mapping.get("vendor_config_id")
        config = await vendor_config_repo.find_config_by_id(vendor_config_id)
        call_api = ((config or {}).get("generic_url_handler") or {}).get("call_api") or {}
        token = call_api.get("auth_credentials", {}).get("token")
        api_url = call_api.get("api_url") or _DEFAULT_API_URL
        if not agent_id or not token:
            logger.warning(
                "[PiopiyBridge] skipping agent_id={} vendor_config_id={} -- missing token in that "
                "vendor_config's generic_url_handler.call_api.auth_credentials".format(agent_id, vendor_config_id)
            )
            continue
        accounts.append({"agent_id": str(agent_id), "token": str(token), "api_url": str(api_url)})
    return accounts


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

    logger.info("[PiopiyBridge] pre-warming container import...")
    _get_container()
    logger.info("[PiopiyBridge] container warm")

    asyncio.run(_async_main())


async def _async_main() -> None:
    accounts = await _load_piopiy_accounts()
    if not accounts:
        raise RuntimeError(
            "No Piopiy accounts configured -- need a vendor_config under a vendor whose "
            "vendor_type={!r}, with generic_url_handler.call_api.auth_credentials.token set, "
            "and at least one active, ai_agent phone_number document with vendor_agent_id "
            "pointing at it.".format(TalkoVendorType.PIOPIY.value)
        )

    max_sessions = int(os.getenv("TELECMI_MAX_SESSIONS", "10"))
    runners: list[PiopiyRunner] = []
    for account in accounts:
        agent_id = account["agent_id"]
        token = account["token"]
        _AGENT_CREDENTIALS[agent_id] = {"token": token, "api_url": account["api_url"]}
        logger.info("[PiopiyBridge] registering worker for agent_id={}...{}".format(agent_id[:8], agent_id[-4:]))
        runners.append(
            PiopiyRunner(
                agent_id=agent_id,
                token=token,
                max_sessions=max_sessions,
                livekit_params=LiveKitParams(
                    audio_in_enabled=True,
                    audio_out_enabled=True,
                    audio_in_sample_rate=SAMPLE_RATE,
                    audio_out_sample_rate=SAMPLE_RATE,
                ),
            )
        )

    logger.info("[PiopiyBridge] serving {} Piopiy account(s) concurrently".format(len(runners)))
    heartbeat = asyncio.create_task(beat_forever(), name="piopiy_heartbeat")  # health check reads its file's age
    try:
        await asyncio.gather(*(runner.serve(bot) for runner in runners))
    finally:
        heartbeat.cancel()


if __name__ == "__main__":
    main()
