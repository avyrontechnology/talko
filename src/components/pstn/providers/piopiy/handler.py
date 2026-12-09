"""Piopiy (TeleCMI v3 AI-agent) PSTN provider: Pipecat/LiveKit-backed, not
WS-backed.

Every other TalkoAbstractPSTNProvider (Tata Tele today) adapts a raw
WebSocket protocol — the provider itself is stateless, translating JSON
events to/from a `ws` that is literally a WebSocket connection. Piopiy has
no such socket: the standalone Piopiy worker (Phase 5) joins each call's
LiveKit room via `pipecat_piopiy.PiopiyRunner`, which hands the worker a
Pipecat `LiveKitTransport` already pointed at the call — not a raw
`livekit.rtc.Room`. That transport's own connect/accept lifecycle
(`PiopiyRunner._handle_job`'s `on_connected` → `job.accept()`) only runs
once a Pipecat `Pipeline` using `transport.input()`/`transport.output()`
is driven by a `PipelineRunner` — there is no supported way to reach the
room directly without that pipeline running. So this module is a thin
Pipecat `FrameProcessor` (same shape as holler-service's own
`MakunaiBridgeProcessor`, placed the same way: directly between
`transport.input()` and `transport.output()`, no AI/STT/TTS stage) that
translates Pipecat's audio frames to/from the exact Tata-shaped event
vocabulary (``{"event": "media"|"mark"|"clear"|"stop", ...}``) the
existing, battle-tested `TalkoVoiceaiRelay` and
`TalkoPSTNBridgeService.handle_call()` already speak — instead of holler's
bespoke makun-ai WS protocol.

- `TalkoPiopiyCallChannel` is both the Pipecat processor inserted into the
  worker's pipeline AND the `ws` TalkoVoiceaiRelay.run() drives: caller
  audio arrives as `InputAudioRawFrame`s via `process_frame` and is
  converted into synthetic "media" events on an internal queue
  (`channel.events()` is the `raw_events` async generator `handle_call()`/
  `TalkoVoiceaiRelay.run()` iterate — the one other providers get from a
  real `ws.receive_text()` loop). Agent audio goes the other way:
  `send_audio_frame`/`send_clear` push `OutputAudioRawFrame`/
  `InterruptionFrame` downstream to Piopiy's own `transport.output()`,
  which captures/publishes them — this module never touches a LiveKit
  `AudioSource`/`Room` directly.
- `TalkoPiopiyProvider` is the stateless `TalkoAbstractPSTNProvider` that
  reads/writes that vocabulary, converting audio via `audioop.ulaw2lin`/
  `lin2ulaw` (same conversion holler-service's own Piopiy bridge already
  does) instead of base64-over-WS.

Self-ack design (deliberate, not a fallback): LiveKit/WebRTC already
smooths jitter at the transport layer, so there is no real mark-ack event
Piopiy will ever send back — unlike Tata, which echoes marks once audio
finishes playing. `send_audio` acks its own label immediately (via
`channel.push_mark_ack`) the moment the frame is pushed downstream, so
TalkoVoiceaiRelay's pacing/backpressure (`pending_marks`,
`RELAY_MAX_PENDING_MARKS`) degrades cleanly to "always acked" instead of
waiting on an ack that can never arrive.
"""

import asyncio
import audioop
import base64
import json
from collections.abc import AsyncIterator

from pipecat.frames.frames import (
    CancelFrame,
    EndFrame,
    Frame,
    InputAudioRawFrame,
    InterruptionFrame,
    OutputAudioRawFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from src.components.pstn.constants import TalkoCallDirection, TalkoPSTNProvider
from src.components.pstn.dto import TalkoCallContext
from src.components.pstn.providers.base import TalkoAbstractPSTNProvider

PIOPIY_SAMPLE_RATE = 8000
PIOPIY_NUM_CHANNELS = 1


class TalkoPiopiyCallChannel(FrameProcessor):
    """The `ws` for one live Piopiy call: a Pipecat FrameProcessor placed
    between `transport.input()` and `transport.output()` in the worker's
    pipeline — see module docstring for why a raw LiveKit room isn't used
    directly.

    Constructed once per call by the Piopiy worker (Phase 5) and built
    into that call's `Pipeline([transport.input(), channel,
    transport.output()])` — it never talks to LiveKit itself, only to
    whatever `transport.input()`/`transport.output()` already do.
    """

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._queue: asyncio.Queue[str | None] = asyncio.Queue()

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)

        if isinstance(frame, InputAudioRawFrame):
            # Caller audio -> voiceai relay. Never pushed further
            # downstream: that would hand the caller's own voice back to
            # transport.output() (same reasoning as MakunaiBridgeProcessor).
            mulaw_bytes = audioop.lin2ulaw(frame.audio, 2)
            payload = base64.b64encode(mulaw_bytes).decode("ascii")
            self._queue.put_nowait(json.dumps({"event": "media", "media": {"payload": payload}}))
            return

        if isinstance(frame, (EndFrame, CancelFrame)):
            self.notify_stop("call_ended" if isinstance(frame, EndFrame) else "cancelled")
            await self.push_frame(frame, direction)
            return

        await self.push_frame(frame, direction)

    async def send_audio_frame(self, pcm16_bytes: bytes) -> None:
        """Push one PCM16 agent-audio frame downstream to Piopiy's
        transport.output() — called by TalkoPiopiyProvider.send_audio."""
        await self.push_frame(
            OutputAudioRawFrame(
                audio=pcm16_bytes,
                sample_rate=PIOPIY_SAMPLE_RATE,
                num_channels=PIOPIY_NUM_CHANNELS,
            ),
            FrameDirection.DOWNSTREAM,
        )

    async def send_clear(self) -> None:
        """Barge-in flush — Pipecat's own InterruptionFrame, the same
        mechanism Gemini Live's realtime path uses (per holler's own
        bridge_processor.py), not a LiveKit AudioSource queue flush."""
        await self.push_frame(InterruptionFrame(), FrameDirection.DOWNSTREAM)

    def notify_stop(self, reason: str = "hangup") -> None:
        """Inject a synthetic stop event — called by the worker when it
        detects the call ended (room disconnect / SIP participant left),
        the same way a real Tata `stop` WS frame would end the relay."""
        self._queue.put_nowait(json.dumps({"event": "stop", "stop": {"reason": reason}}))

    def push_mark_ack(self, label: str) -> None:
        """Self-ack a per-frame mark — see TalkoPiopiyProvider.send_audio."""
        self._queue.put_nowait(json.dumps({"event": "mark", "mark": {"name": label}}))

    async def events(self) -> AsyncIterator[str]:
        """The `raw_events` TalkoPSTNBridgeService.handle_call() /
        TalkoVoiceaiRelay.run() iterate."""
        while True:
            item = await self._queue.get()
            if item is None:
                return
            yield item

    async def close(self) -> None:
        """Called by TalkoVoiceaiRelay.run() when the voiceai leg closes
        first — ends events() so handle_call()'s dispatch loop can stop."""
        self._queue.put_nowait(None)


class TalkoPiopiyProvider(TalkoAbstractPSTNProvider):
    """Adapts a Pipecat/LiveKit-backed Piopiy call to TalkoAbstractPSTNProvider.

    parse_start_event reads the Piopiy worker's own packaged dict (NOT a
    WS JSON frame) — see parse_start_event's docstring for the exact shape
    the worker must produce. Every other method operates on the synthetic
    Tata-shaped events TalkoPiopiyCallChannel produces/consumes.
    """

    async def parse_start_event(self, raw_event: dict) -> TalkoCallContext:
        """Build a TalkoCallContext from the Piopiy worker's own call info.

        raw_event is ``{"event": "start", "start": {...}}``, mirroring
        TalkoTataTeleEvents' own nesting so TalkoPSTNBridgeService.handle_call()'s
        shared (not provider-specific) direction/to-number reads off
        ``raw_event["start"]`` keep working unchanged. The Piopiy worker
        populates ``start`` from TeleCMI's own `call` object:
            call_id:       str  — Piopiy's call identifier
            direction:     str  — "inbound" | "outbound"
            from_number:   str  — inbound: the customer; outbound: our DID
                                  (the caller_id TalkoPiopiyCallHandler.make_call
                                  dialled with)
            to_number:     str  — inbound: our DID; outbound: the customer
            agent_id:      str  — Piopiy's AI agent id (informational only;
                                  voiceai's own agent is resolved from the
                                  DID, same as every other provider)
        """
        start = raw_event["start"]
        direction = TalkoCallDirection(start.get("direction", "inbound"))
        is_inbound = direction == TalkoCallDirection.INBOUND
        return TalkoCallContext(
            provider=TalkoPSTNProvider.PIOPIY,
            call_sid=start["call_id"],
            # Piopiy has no separate stream identifier distinct from the
            # call itself (unlike Tata's callSid/streamSid pair) -- reuse
            # call_id. voiceai's TalkoInputHandler.call_start() falls back
            # to this when it can't find callSid/streamSid in the start
            # event, same convention holler's own worker uses
            # (ctx.stream_sid = ctx.stream_sid or ctx.call_sid).
            stream_sid=start["call_id"],
            did_number=start["to_number"] if is_inbound else start["from_number"],
            caller_number=start["from_number"] if is_inbound else start["to_number"],
            direction=direction,
        )

    async def send_audio(
        self,
        ws: "TalkoPiopiyCallChannel",
        audio_bytes: bytes,
        label: str | None = None,
        stream_sid: str = "",
        chunk: int = 1,
    ) -> None:
        """Push one μ-law audio chunk downstream as agent audio, then
        self-ack immediately if labelled — see module docstring."""
        pcm16_bytes = audioop.ulaw2lin(audio_bytes, 2)
        await ws.send_audio_frame(pcm16_bytes)
        if label is not None:
            ws.push_mark_ack(label)

    async def send_clear(self, ws: "TalkoPiopiyCallChannel", stream_sid: str = "") -> None:
        """Flush queued-but-unplayed agent audio on barge-in."""
        await ws.send_clear()

    def is_media_event(self, event: dict) -> bool:
        return event.get("event") == "media"

    def get_audio_payload(self, event: dict) -> bytes:
        return base64.b64decode(event["media"]["payload"])

    def is_stop_event(self, event: dict) -> bool:
        return event.get("event") == "stop"

    def get_stop_reason(self, event: dict) -> str:
        return event.get("stop", {}).get("reason", "unknown")

    def is_mark_ack(self, event: dict) -> bool:
        return event.get("event") == "mark"

    def get_mark_label(self, event: dict) -> str:
        return event.get("mark", {}).get("name", "")
