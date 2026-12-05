"""Interpreter voice queue, playback echo filter, privacy routing, and Gemini 3.8 TTS voice separation."""

from __future__ import annotations

import uuid

from kiro_api.ai import voice as V
from kiro_api.config import get_settings
from kiro_worker import interpreter as I


def test_recipients_never_include_speaker():
    speaker = "u-nurse"
    assert I.recipients(speaker, [speaker, "u-patient"]) == ["u-patient"]
    assert I.recipients(speaker, [speaker]) == []


def test_permissions_plan_scopes_each_listener_to_own_track():
    plan = I.permissions_plan({"p1": "sid-1", "n1": "sid-2"})
    assert plan == [("user:n1", ["sid-2"]), ("user:p1", ["sid-1"])]


def test_listener_queue_replaces_corrections_and_drops_stale():
    q = I.ListenerQueue(max_lag_s=20.0)
    s1, s2 = uuid.uuid4(), uuid.uuid4()
    q.push(I.InterpItem(s1, "n", "p", "zh", "old", speech_end=100.0))
    q.push(I.InterpItem(s1, "n", "p", "zh", "corrected", speech_end=100.0))
    q.push(I.InterpItem(s2, "n", "p", "zh", "fresh", speech_end=130.0))
    assert len(q) == 2

    # At now=135, s1 (age 35s > 20s) is dropped and s2 (age 5s) is popped.
    item, dropped = q.pop_fresh(now=135.0)
    assert item is not None and item.segment_id == s2
    assert len(dropped) == 1 and dropped[0].text == "corrected"


def test_playback_echo_filter_detects_overlap_and_ignores_later_speech():
    f = I.PlaybackEchoFilter()
    f.record("p1", 10.0, 12.0, "Please take one tablet after breakfast.")
    assert f.is_echo("p1", 10.5, 12.5, "Please take one tablet after breakfast")
    assert not f.is_echo("p1", 30.0, 32.0, "Please take one tablet after breakfast")
    assert not f.is_echo("p1", 10.5, 12.5, "Thank you nurse, see you on Thursday")


def test_interpreter_voice_is_separate_from_companion_and_off_without_provider():
    mock_s = get_settings().model_copy(update={"ai_mode": "mock", "gemini_api_key": ""})
    assert V.interpreter_voice(mock_s, "female") is None
    assert V.companion_voice(mock_s, "en") is None

    live_s = get_settings().model_copy(update={"ai_mode": "live", "gemini_api_key": "test-key"})
    vf = V.interpreter_voice(live_s, "female")
    vm = V.interpreter_voice(live_s, "male")
    vc = V.companion_voice(live_s, "zh")
    assert vf is not None and vm is not None and vc is not None
    assert vf.model == "gemini-3.8-flash-lite-tts"
    assert vm.model == "gemini-3.8-flash-lite-tts"
    assert vc.model == "gemini-3.8-flash-tts"
    assert vf.voice != vm.voice
    assert vf.style != vc.style
