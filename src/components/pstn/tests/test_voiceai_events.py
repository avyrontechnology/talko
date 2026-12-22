import copy
import json

from src.components.pstn.voiceai_events import forward_to_voiceai, parse_from_voiceai


def _tata_start():
    return {
        "event": "start",
        "streamSid": "MZ123",
        "start": {
            "callSid": "CA123",
            "streamSid": "MZ123",
            "from": "919812345678",
            "to": "918045678901",
            "direction": "outbound",
        },
    }


class TestForwardToVoiceai:
    def test_start_forwarded_verbatim(self):
        event = _tata_start()
        out = json.loads(forward_to_voiceai(event))
        assert out["start"]["callSid"] == "CA123"
        assert out["start"]["streamSid"] == "MZ123"

    def test_media_gets_timestamp_from_chunk(self):
        event = {
            "event": "media",
            "streamSid": "MZ123",
            "media": {"payload": "aGk=", "chunk": 50},
        }
        out = json.loads(forward_to_voiceai(event))
        assert out["media"]["payload"] == "aGk="
        assert out["media"]["chunk"] == 50  # tata field preserved
        assert out["media"]["timestamp"] == 1000  # 50 chunks * 20ms

    def test_media_keeps_existing_timestamp(self):
        event = {
            "event": "media",
            "media": {"payload": "aGk=", "chunk": 3, "timestamp": 999},
        }
        out = json.loads(forward_to_voiceai(event))
        assert out["media"]["timestamp"] == 999

    def test_media_without_chunk_uses_hint(self):
        event = {"event": "media", "media": {"payload": "aGk="}}
        out = json.loads(forward_to_voiceai(event, chunk_hint=420))
        assert out["media"]["timestamp"] == 420

    def test_does_not_mutate_input(self):
        event = {"event": "media", "media": {"payload": "aGk=", "chunk": 1}}
        forward_to_voiceai(event)
        assert "timestamp" not in event["media"]

    def test_mark_and_stop_forwarded(self):
        mark = {"event": "mark", "streamSid": "MZ1", "mark": {"name": "m1"}}
        assert json.loads(forward_to_voiceai(mark))["mark"]["name"] == "m1"
        stop = {"event": "stop", "streamSid": "MZ1", "stop": {"reason": "hangup"}}
        assert json.loads(forward_to_voiceai(stop))["event"] == "stop"

    def test_connected_and_clear_dropped(self):
        assert forward_to_voiceai({"event": "connected"}) is None
        assert forward_to_voiceai({"event": "clear", "streamSid": "MZ1"}) is None
        assert forward_to_voiceai({"event": "weird"}) is None


class TestParseFromVoiceai:
    def test_media(self):
        import base64

        raw = json.dumps(
            {"event": "media", "streamSid": "MZ1", "media": {"payload": base64.b64encode(b"\x01\x02").decode()}}
        )
        kind, payload = parse_from_voiceai(raw)
        assert kind == "media" and payload == b"\x01\x02"

    def test_media_bad_payload_ignored(self):
        raw = json.dumps({"event": "media", "media": {}})
        assert parse_from_voiceai(raw) == (None, None)

    def test_mark_name_preserved(self):
        raw = json.dumps({"event": "mark", "streamSid": "MZ1", "mark": {"name": "uuid-1"}})
        assert parse_from_voiceai(raw) == ("mark", "uuid-1")

    def test_mark_without_name_ignored(self):
        assert parse_from_voiceai('{"event": "mark"}') == (None, None)

    def test_clear(self):
        assert parse_from_voiceai('{"event": "clear", "streamSid": "MZ1"}') == ("clear", None)

    def test_garbage_ignored(self):
        assert parse_from_voiceai("not json") == (None, None)
        assert parse_from_voiceai('{"event": "connected"}') == (None, None)

    def test_input_event_copy_untouched(self):
        event = _tata_start()
        snapshot = copy.deepcopy(event)
        forward_to_voiceai(event)
        assert event == snapshot


class TestWithCallParameters:
    def test_adds_only_the_two_whitelisted_values_as_strings(self):
        from src.components.pstn.voiceai_events import with_call_parameters

        event = _tata_start()
        out = with_call_parameters(
            event, {"external_ref": "att_1-A", "max_call_duration_seconds": 120, "voiceai_agent_id": "x", "cdr_id": "c"}
        )
        assert out["start"]["customParameters"] == {"external_ref": "att_1-A", "max_call_duration_seconds": "120"}
        assert "customParameters" not in event["start"]  # input untouched
        assert out["start"]["callSid"] == event["start"]["callSid"]

    def test_nothing_to_add_returns_the_event_unchanged(self):
        from src.components.pstn.voiceai_events import with_call_parameters

        event = _tata_start()
        for ctx in (None, {}, "x", {"voiceai_agent_id": "a"}):
            assert with_call_parameters(event, ctx) is event

    def test_invalid_values_are_dropped(self):
        from src.components.pstn.voiceai_events import with_call_parameters

        event = _tata_start()
        bad = {"external_ref": "bad ref!", "max_call_duration_seconds": True}
        assert with_call_parameters(event, bad) is event
        for cap in (0, -1, 100000, "60", 1.5):
            assert with_call_parameters(event, {"max_call_duration_seconds": cap}) is event
        assert with_call_parameters(event, {"external_ref": "a" * 65}) is event

    def test_event_without_a_start_envelope_is_left_alone(self):
        from src.components.pstn.voiceai_events import with_call_parameters

        media = {"event": "media", "media": {"payload": "AA=="}}
        assert with_call_parameters(media, {"external_ref": "a"}) is media

    def test_existing_custom_parameters_are_kept(self):
        from src.components.pstn.voiceai_events import with_call_parameters

        event = _tata_start()
        event["start"]["customParameters"] = {"keep": "me"}
        out = with_call_parameters(event, {"external_ref": "r1"})
        assert out["start"]["customParameters"] == {"keep": "me", "external_ref": "r1"}
