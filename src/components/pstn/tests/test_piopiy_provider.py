import base64
import json
from unittest.mock import AsyncMock

import pytest
from pipecat.frames.frames import CancelFrame, EndFrame, InputAudioRawFrame, InterruptionFrame, OutputAudioRawFrame
from pipecat.processors.frame_processor import FrameDirection

from src.components.pstn.constants import TalkoCallDirection, TalkoPSTNProvider
from src.components.pstn.providers.piopiy.handler import TalkoPiopiyCallChannel, TalkoPiopiyProvider


async def _collect(aiter, limit: int):
    """Pull up to `limit` items from an async generator without blocking forever."""
    items = []
    async for item in aiter:
        items.append(item)
        if len(items) >= limit:
            break
    return items


class TestParseStartEvent:
    @pytest.mark.asyncio
    async def test_inbound(self):
        provider = TalkoPiopiyProvider()
        raw_event = {
            "event": "start",
            "start": {
                "call_id": "piopiy-call-1",
                "agent_id": "agent-xyz",
                "direction": "inbound",
                "from_number": "+918103492952",
                "to_number": "917965802977",
            },
        }

        ctx = await provider.parse_start_event(raw_event)

        assert ctx.provider == TalkoPSTNProvider.PIOPIY
        assert ctx.call_sid == "piopiy-call-1"
        assert ctx.stream_sid == "piopiy-call-1"
        assert ctx.did_number == "917965802977"
        assert ctx.caller_number == "+918103492952"
        assert ctx.direction == TalkoCallDirection.INBOUND

    @pytest.mark.asyncio
    async def test_outbound(self):
        provider = TalkoPiopiyProvider()
        raw_event = {
            "event": "start",
            "start": {
                "call_id": "piopiy-call-2",
                "direction": "outbound",
                "from_number": "917965802977",
                "to_number": "+918103492952",
            },
        }

        ctx = await provider.parse_start_event(raw_event)

        assert ctx.did_number == "917965802977"
        assert ctx.caller_number == "+918103492952"
        assert ctx.direction == TalkoCallDirection.OUTBOUND


class TestSendAudio:
    @pytest.mark.asyncio
    async def test_pushes_output_frame_and_self_acks(self):
        provider = TalkoPiopiyProvider()
        channel = TalkoPiopiyCallChannel()
        channel.push_frame = AsyncMock()

        mulaw_bytes = b"\xff" * 160
        await provider.send_audio(channel, mulaw_bytes, label="voiceai-chunk-1")

        channel.push_frame.assert_awaited_once()
        (frame, direction) = channel.push_frame.call_args[0]
        assert isinstance(frame, OutputAudioRawFrame)
        assert frame.sample_rate == 8000
        assert frame.num_channels == 1
        assert direction == FrameDirection.DOWNSTREAM

        acked = await channel._queue.get()
        assert json.loads(acked) == {"event": "mark", "mark": {"name": "voiceai-chunk-1"}}

    @pytest.mark.asyncio
    async def test_no_label_skips_self_ack(self):
        provider = TalkoPiopiyProvider()
        channel = TalkoPiopiyCallChannel()
        channel.push_frame = AsyncMock()

        await provider.send_audio(channel, b"\xff" * 160, label=None)

        channel.push_frame.assert_awaited_once()
        assert channel._queue.empty()


class TestSendClear:
    @pytest.mark.asyncio
    async def test_pushes_interruption_frame(self):
        provider = TalkoPiopiyProvider()
        channel = TalkoPiopiyCallChannel()
        channel.push_frame = AsyncMock()

        await provider.send_clear(channel)

        channel.push_frame.assert_awaited_once()
        (frame, direction) = channel.push_frame.call_args[0]
        assert isinstance(frame, InterruptionFrame)
        assert direction == FrameDirection.DOWNSTREAM


class TestEventVocabulary:
    def setup_method(self):
        self.provider = TalkoPiopiyProvider()

    def test_is_media_event(self):
        assert self.provider.is_media_event({"event": "media"})
        assert not self.provider.is_media_event({"event": "stop"})

    def test_get_audio_payload(self):
        payload = base64.b64encode(b"abc").decode("ascii")
        assert self.provider.get_audio_payload({"media": {"payload": payload}}) == b"abc"

    def test_is_stop_event(self):
        assert self.provider.is_stop_event({"event": "stop"})
        assert not self.provider.is_stop_event({"event": "media"})

    def test_get_stop_reason_present_and_absent(self):
        assert self.provider.get_stop_reason({"stop": {"reason": "hangup"}}) == "hangup"
        assert self.provider.get_stop_reason({}) == "unknown"

    def test_is_mark_ack(self):
        assert self.provider.is_mark_ack({"event": "mark"})
        assert not self.provider.is_mark_ack({"event": "media"})

    def test_get_mark_label(self):
        assert self.provider.get_mark_label({"mark": {"name": "voiceai-chunk-5"}}) == "voiceai-chunk-5"
        assert self.provider.get_mark_label({}) == ""


class TestCallChannel:
    @pytest.mark.asyncio
    async def test_notify_stop_and_mark_ack_order_preserved(self):
        channel = TalkoPiopiyCallChannel()
        channel.push_mark_ack("voiceai-chunk-1")
        channel.notify_stop("hangup")

        items = await _collect(channel.events(), 2)

        assert json.loads(items[0]) == {"event": "mark", "mark": {"name": "voiceai-chunk-1"}}
        assert json.loads(items[1]) == {"event": "stop", "stop": {"reason": "hangup"}}

    @pytest.mark.asyncio
    async def test_process_frame_converts_caller_audio_to_media_event(self):
        channel = TalkoPiopiyCallChannel()
        channel.push_frame = AsyncMock()

        pcm16 = b"\x00\x00" * 160  # 160 samples of silence
        frame = InputAudioRawFrame(audio=pcm16, sample_rate=8000, num_channels=1)

        await channel.process_frame(frame, FrameDirection.DOWNSTREAM)

        # Never forwarded downstream -- that would echo the caller's own voice back.
        channel.push_frame.assert_not_called()

        items = await _collect(channel.events(), 1)
        event = json.loads(items[0])
        assert event["event"] == "media"
        decoded = base64.b64decode(event["media"]["payload"])
        assert len(decoded) == 160  # μ-law: one byte per sample

    @pytest.mark.asyncio
    async def test_process_frame_end_frame_notifies_stop_and_propagates(self):
        channel = TalkoPiopiyCallChannel()
        channel.push_frame = AsyncMock()

        end_frame = EndFrame()
        await channel.process_frame(end_frame, FrameDirection.DOWNSTREAM)

        channel.push_frame.assert_awaited_once_with(end_frame, FrameDirection.DOWNSTREAM)
        items = await _collect(channel.events(), 1)
        assert json.loads(items[0]) == {"event": "stop", "stop": {"reason": "call_ended"}}

    @pytest.mark.asyncio
    async def test_process_frame_cancel_frame_notifies_stop_and_propagates(self):
        channel = TalkoPiopiyCallChannel()
        channel.push_frame = AsyncMock()

        cancel_frame = CancelFrame()
        await channel.process_frame(cancel_frame, FrameDirection.UPSTREAM)

        channel.push_frame.assert_awaited_once_with(cancel_frame, FrameDirection.UPSTREAM)
        items = await _collect(channel.events(), 1)
        assert json.loads(items[0]) == {"event": "stop", "stop": {"reason": "cancelled"}}

    @pytest.mark.asyncio
    async def test_close_ends_events(self):
        channel = TalkoPiopiyCallChannel()

        await channel.close()

        items = await _collect(channel.events(), 1)
        assert items == []
