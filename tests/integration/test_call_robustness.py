"""Turn-taking aids for two-way captioned calls: read-back handshake, display receipts, cues, echo suppression."""

from __future__ import annotations

import uuid

import pytest
from conftest import allow_captions, mark_online
from sqlalchemy import select

from kiro_api.ai import adapters
from kiro_api.ai.adapters import MockDrafter, MockSummarizer, TextAI, TranslationResult, UnavailableAdapter
from kiro_api.db import session_scope
from kiro_api.domain import transcripts as T
from kiro_api.models import Event, Readback
from kiro_worker.echo import EchoDetector, Utterance


class DictTranslator:
    name = "dict"

    def __init__(self, table):
        self.table = table

    async def translate(self, text, source, target, glossary=None):
        return TranslationResult(self.table.get(text, f"<{text}>"), source, target, provider="dict")


async def _live_call(login):
    lin, aisha = await login("lin"), await login("aisha")
    await mark_online("nurse.aisha@demo.kiro")
    conv = (await lin.get("/v1/conversations")).json()[0]
    call = (await lin.post(f"/v1/conversations/{conv['id']}/calls", {})).json()
    call = (await aisha.post(f"/v1/calls/{call['id']}/accept", {"expected_version": call["version"]})).json()
    await allow_captions(call["id"], lin, aisha)
    return lin, aisha, conv, uuid.UUID(call["id"])


def _use(table):
    adapters.set_override(TextAI(DictTranslator(table), MockDrafter(), MockSummarizer(), UnavailableAdapter("x"),
                                 "live", "test"))


@pytest.fixture
def readbacks_on(monkeypatch):
    """Read-backs are off by default since Amendment B; these tests exercise the code behind the flag."""
    from kiro_api.config import get_settings

    monkeypatch.setattr(get_settings(), "readbacks_enabled", True)


async def test_readbacks_off_by_default(login):
    lin, aisha, conv, cid = await _live_call(login)
    _use({"Is Thursday at 3 pm okay for you?": "星期四下午三点可以吗？"})
    s = await T.open_segment(cid, uuid.UUID(aisha.me["id"]), "nurse", None, "en", "test")
    await T.finalize_segment(s, "Is Thursday at 3 pm okay for you?")
    await T.translate_segment(s)
    assert (await lin.get(f"/v1/calls/{cid}/transcript")).json()["readbacks"] == []


async def test_readback_created_for_critical_caption_and_only_listener_answers(login, readbacks_on):
    lin, aisha, conv, cid = await _live_call(login)
    _use({"Is Thursday at 3 pm okay for you?": "星期四下午三点可以吗？", "Hello there": "你好"})
    nid = uuid.UUID(aisha.me["id"])
    s1 = await T.open_segment(cid, nid, "nurse", None, "en", "test")
    await T.finalize_segment(s1, "Hello there")
    await T.translate_segment(s1)
    s2 = await T.open_segment(cid, nid, "nurse", None, "en", "test")
    await T.finalize_segment(s2, "Is Thursday at 3 pm okay for you?")
    await T.translate_segment(s2)
    tr = (await lin.get(f"/v1/calls/{cid}/transcript")).json()
    assert len(tr["readbacks"]) == 1  # small talk gets no read-back
    rb = tr["readbacks"][0]
    assert rb["listener_user_id"] == lin.me["id"] and rb["status"] == "pending"
    assert rb["items"] == ["星期四", "下午三点"] and rb["shown_text"] == "星期四下午三点可以吗？"
    # the speaker cannot answer their own read-back
    assert (await aisha.post(f"/v1/readbacks/{rb['id']}/respond", {"response": "confirmed"})).status_code == 404
    r = (await lin.post(f"/v1/readbacks/{rb['id']}/respond", {"response": "unclear"})).json()
    assert r["status"] == "unclear" and r["responded_at"]
    assert (await lin.post(f"/v1/readbacks/{rb['id']}/respond", {"response": "unclear"})).status_code == 200  # idempotent
    assert (await lin.post(f"/v1/readbacks/{rb['id']}/respond", {"response": "confirmed"})).status_code == 409
    # the same caption never gets a second read-back for the same revision
    await T.translate_segment(s2)
    async with session_scope() as db:
        assert len((await db.execute(select(Readback))).scalars().all()) == 1


async def test_correction_supersedes_pending_readback(login, readbacks_on):
    lin, aisha, conv, cid = await _live_call(login)
    _use({"我想改到星期四下午三点": "I'd like to change it to Thursday at 3 pm",
          "我想改到星期五下午三点": "I'd like to change it to Friday at 3 pm"})
    pid = uuid.UUID(lin.me["id"])
    s = await T.open_segment(cid, pid, "patient", None, "zh", "test")
    await T.finalize_segment(s, "我想改到星期四下午三点")
    await T.translate_segment(s)
    seg = [x for x in (await aisha.get(f"/v1/calls/{cid}/transcript")).json()["segments"] if x["id"] == str(s)][0]
    r = await aisha.patch(f"/v1/transcript-segments/{s}", {"expected_revision": seg["revision"],
                                                          "text": "我想改到星期五下午三点", "reason": "misheard day"})
    assert r.status_code == 200
    from kiro_api.tasks import drain
    await drain()
    async with session_scope() as db:
        rbs = sorted((await db.execute(select(Readback))).scalars().all(), key=lambda x: x.segment_revision)
    assert [x.status for x in rbs] == ["superseded", "pending"]
    assert rbs[1].listener_user_id == uuid.UUID(aisha.me["id"]) and "Friday" in rbs[1].items


async def test_captions_shown_receipt_only_for_other_persons_finals(login):
    lin, aisha, conv, cid = await _live_call(login)
    nid, pid = uuid.UUID(aisha.me["id"]), uuid.UUID(lin.me["id"])
    a = await T.open_segment(cid, nid, "nurse", None, "en", "test")
    await T.finalize_segment(a, "Hello")
    b = await T.open_segment(cid, pid, "patient", None, "zh", "test")
    await T.finalize_segment(b, "你好")
    p = await T.open_segment(cid, nid, "nurse", None, "en", "test")  # still partial
    r = (await lin.post(f"/v1/calls/{cid}/captions-shown", {"segment_ids": [str(a), str(b), str(p)]})).json()
    assert r["marked"] == 1  # own caption and partials are not receipts
    assert (await lin.post(f"/v1/calls/{cid}/captions-shown", {"segment_ids": [str(a)]})).json()["marked"] == 0
    seg = [x for x in (await aisha.get(f"/v1/calls/{cid}/transcript")).json()["segments"] if x["id"] == str(a)][0]
    assert seg["shown_to_listener_at"]
    tan = await login("tan")
    assert (await tan.post(f"/v1/calls/{cid}/captions-shown", {"segment_ids": [str(a)]})).status_code == 404


async def test_cues_are_rate_limited_and_need_a_live_call(login):
    lin, aisha, conv, cid = await _live_call(login)
    assert (await lin.post(f"/v1/calls/{cid}/cues", {"kind": "repeat"})).status_code == 200
    assert (await lin.post(f"/v1/calls/{cid}/cues", {"kind": "slower"})).status_code == 429
    assert (await lin.post(f"/v1/calls/{cid}/cues", {"kind": "shout"})).status_code == 422
    async with session_scope() as db:
        ev = (await db.execute(select(Event).where(Event.type == "call.cue"))).scalar_one()
    assert ev.payload["kind"] == "repeat" and ev.payload["from_role"] == "patient" and ev.audience == "all"
    await aisha.post(f"/v1/calls/{cid}/end")
    assert (await aisha.post(f"/v1/calls/{cid}/cues", {"kind": "wait"})).status_code == 409


async def test_echo_segment_is_suppressed_and_hidden_state(login):
    lin, aisha, conv, cid = await _live_call(login)
    pid = uuid.UUID(lin.me["id"])
    s = await T.open_segment(cid, pid, "patient", None, "zh", "test")
    await T.finalize_segment(s, "Is Thursday okay")
    await T.suppress_segment(s, "echo_suppressed")
    seg = [x for x in (await aisha.get(f"/v1/calls/{cid}/transcript")).json()["segments"] if x["id"] == str(s)][0]
    assert seg["state"] == "suppressed" and seg["uncertainty_reasons"] == ["echo_suppressed"]


def test_echo_detector_rules():
    d = EchoDetector()
    loud = Utterance("n1", "nurse", "Is Thursday at 3 pm okay for you?", start=10.0, rms=3000)
    assert d.check(loud, now=12) is None
    leak = Utterance("p1", "patient", "is thursday at 3pm okay for you", start=10.4, rms=500)
    assert d.check(leak, now=12.5) is leak  # simultaneous, similar, quieter -> echo
    # a patient repeating the nurse AFTER she finished is a read-back, not echo
    again = Utterance("p2", "patient", "Thursday at 3 pm okay", start=14.0, rms=2500)
    assert d.check(again, now=15) is None
    # if the quieter copy finalises first, the earlier one is the victim
    d2 = EchoDetector()
    early_leak = Utterance("p", "patient", "See you on Friday morning", start=1.0, rms=400)
    assert d2.check(early_leak, now=2) is None
    real = Utterance("n", "nurse", "See you on Friday morning", start=0.8, rms=2800)
    assert d2.check(real, now=2.2) is early_leak
    # same speaker never counts
    d3 = EchoDetector()
    d3.check(Utterance("a", "nurse", "okay okay", start=0, rms=100), now=0)
    assert d3.check(Utterance("b", "nurse", "okay okay", start=0.2, rms=50), now=1) is None


async def test_presence_transitions_activate_and_reconnect_call(login):
    """WebRTC signaling presence transitions the call active when both join and reconnecting when one drops."""
    from kiro_api.db import session_scope
    from kiro_api.domain.calls import on_participant

    lin, aisha, conv, cid = await _live_call(login)
    room = (await lin.post(f"/v1/calls/{cid}/media-token")).json()["room"]
    async with session_scope() as db:
        await on_participant(db, room, f"user:{lin.me['id']}", True)
        await on_participant(db, room, f"user:{aisha.me['id']}", True)
        await db.commit()
    assert (await lin.get(f"/v1/calls/{cid}")).json()["status"] == "active"
    async with session_scope() as db:
        await on_participant(db, room, f"user:{lin.me['id']}", False)
        await db.commit()
    assert (await lin.get(f"/v1/calls/{cid}")).json()["status"] == "reconnecting"
