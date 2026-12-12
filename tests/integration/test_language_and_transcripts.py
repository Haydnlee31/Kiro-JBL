"""L02, L03, L04, M01 and transcript/translation ordering invariants."""

from __future__ import annotations

import asyncio
import uuid
from unittest.mock import AsyncMock

import pytest
from conftest import allow_captions, mark_online

from kiro_api.ai import adapters
from kiro_api.ai.adapters import MockDrafter, MockSummarizer, TextAI, TranslationResult
from kiro_api.ai.checks import crosscheck
from kiro_api.domain import transcripts as T

# ---------------------------------------------------------------- L03 deterministic cross-checks


@pytest.mark.parametrize("src,tgt,reasons", [
    ("我没有吃早上的药", "I did not take my morning medicine", []),
    ("我没有吃早上的药", "I took my morning medicine", ["negation_mismatch"]),
    ("每天吃两粒", "Take 2 tablets every day", []),
    ("每天吃两粒", "Take 3 tablets every day", ["number_mismatch"]),
    ("星期四下午三点", "Thursday at 3 pm", []),
    ("星期四下午三点", "Thursday at 15:00", []),
    ("下午三点半", "3:30 p.m.", []),
    ("上午九点零五分", "9:05 AM", []),
    ("上午九点", "9 pm", ["number_mismatch"]),
    ("下午三点半", "3:20 pm", ["number_mismatch"]),
    ("十四个苹果。", "Two apples.", ["number_mismatch"]),
    ("下午两点带十四个苹果", "Bring 14 apples at 2 pm", []),
    ("下午两点带十四个苹果", "Bring 2 apples at 14:00", ["number_mismatch"]),
    ("零", "none available", ["number_mismatch", "negation_mismatch"]),
    ("二零二六年", "2026", []),
    ("星期四下午三点", "Tuesday at 3 pm", ["number_mismatch"]),
    ("十二月三号", "December 3", []),
    ("十二月三号", "November 3", ["number_mismatch"]),
    ("我没有吃药", "I didn\u2019t take the medicine", []),
    ("吃半粒", "take half a tablet", []),
    ("一天三次，每次10毫克", "three times a day, 10 mg each time", []),
])
def test_L03_crosscheck(src, tgt, reasons):
    assert crosscheck(src, "zh", tgt, "en") == reasons
    assert crosscheck(tgt, "en", src, "zh") == reasons


class FlakyTranslator:
    name = "flaky"

    def __init__(self):
        self.calls = 0
        self.release = asyncio.Event()

    async def translate(self, text, source, target, glossary=None):
        self.calls += 1
        if self.calls == 1:
            await self.release.wait()  # first (stale) translation is slow
        return TranslationResult(f"EN:{text}", source, target, provider="flaky")


async def _call(login):
    lin, aisha = await login("lin"), await login("aisha")
    await mark_online("nurse.aisha@demo.kiro")
    conv = (await lin.get("/v1/conversations")).json()[0]
    call = (await lin.post(f"/v1/conversations/{conv['id']}/calls", {})).json()
    call = (await aisha.post(f"/v1/calls/{call['id']}/accept", {"expected_version": call["version"]})).json()
    await allow_captions(call["id"], lin, aisha)
    return lin, aisha, conv, uuid.UUID(call["id"])


async def test_withdrawal_rejects_partial_and_late_captions_even_after_reconsent(login):
    patient, nurse, _, call_id = await _call(login)
    path = f"/v1/calls/{call_id}"
    initial = (await patient.get(path)).json()["version"]
    speaker = uuid.UUID(patient.me["id"])
    segment = await T.open_segment(call_id, speaker, "patient", None, "zh", "test", capture_version=initial)
    assert await T.update_partial(segment, "uncommitted")
    await nurse.post(path + "/transcription-consent", {"consent": False})
    assert await T.open_segment(call_id, speaker, "patient", None, "zh", "test") is None
    await nurse.post(path + "/transcription-consent", {"consent": True})
    assert not await T.update_partial(segment, "late text")
    assert not await T.finalize_segment(segment, "late final")
    assert not await T.batch_capture_permitted(call_id, initial)
    assert await T.open_segment(call_id, speaker, "patient", None, "zh", "test", capture_version=initial) is None
    assert await T.open_segment(call_id, speaker, "patient", None, "zh", "test") is not None
    assert "uncommitted" not in (await patient.get(path + "/transcript")).text


@pytest.mark.parametrize("clarification,spans", [(True, []), (False, ["unclear word"])])
async def test_flagged_translation_is_never_spoken(login, monkeypatch, clarification, spans):
    patient, _, _, call_id = await _call(login)
    segment = await T.open_segment(call_id, uuid.UUID(patient.me["id"]), "patient", None, "zh", "test")
    assert await T.finalize_segment(segment, "下午好")
    result = TranslationResult("Good afternoon", "zh", "en", uncertain_spans=spans, clarification_needed=clarification)
    monkeypatch.setattr(T, "translate_checked", AsyncMock(return_value=result))
    play = AsyncMock()
    await T.translate_segment(segment, on_ready=play)
    play.assert_not_awaited()


async def test_L02_ordering_duplicates_and_stale_translation(login):
    lin, aisha, conv, cid = await _call(login)
    pid, nid = uuid.UUID(lin.me["id"]), uuid.UUID(aisha.me["id"])
    # Interleaved speakers; finals arrive out of order (nurse's final first).
    a = await T.open_segment(cid, pid, "patient", None, "zh", "test")
    b = await T.open_segment(cid, nid, "nurse", None, "en", "test")
    await T.update_partial(a, "我想")
    await T.update_partial(b, "Hello")
    assert await T.finalize_segment(b, "Hello, how can I help?")
    assert await T.finalize_segment(a, "我想改预约")
    assert not await T.finalize_segment(a, "我想改预约（重复）")  # duplicate final ignored
    assert not await T.update_partial(a, "late partial")  # partial after final ignored
    tr = (await aisha.get(f"/v1/calls/{cid}/transcript")).json()
    segs = [s for s in tr["segments"] if s["state"] in ("final", "corrected")]
    assert [s["utterance_seq"] for s in segs] == [1, 2]
    assert [s["speaker_role"] for s in segs] == ["patient", "nurse"]
    assert segs[0]["text"] == "我想改预约"
    assert all(s["provider_confidence"] is None for s in segs)  # L04
    assert all(s["timing_kind"] == "app_arrival" for s in segs)  # not presented as acoustic word timing

    # Stale translation must not overwrite a newer revision's translation.
    flaky = FlakyTranslator()
    adapters.set_override(TextAI(flaky, MockDrafter(), MockSummarizer(), None, "mock", "test"))
    slow = asyncio.create_task(T.translate_segment(a))  # translating revision N (slow)
    await asyncio.sleep(0.1)
    seg = next(s for s in tr["segments"] if s["id"] == str(a))
    r = await aisha.patch(f"/v1/transcript-segments/{a}", {"expected_revision": seg["revision"], "text": "我想取消预约",
                                                           "reason": "misheard"})
    assert r.status_code == 200
    await T.translate_segment(a)  # translation for the corrected revision
    flaky.release.set()
    await slow
    tr = (await aisha.get(f"/v1/calls/{cid}/transcript")).json()
    seg = next(s for s in tr["segments"] if s["id"] == str(a))
    assert seg["translation"]["text"] == "EN:我想取消预约"
    assert seg["machine_text"] == "我想改预约"
    adapters.set_override(None)


async def test_partial_captions_are_provisional_and_gap_markers(login):
    lin, aisha, conv, cid = await _call(login)
    s = await T.open_segment(cid, uuid.UUID(lin.me["id"]), "patient", None, "zh", "test")
    await T.update_partial(s, "我")
    tr = (await lin.get(f"/v1/calls/{cid}/transcript")).json()
    assert tr["segments"][0]["state"] == "partial" and tr["segments"][0]["translation"] is None
    await T.fail_segment(s, "transcription_interrupted")
    await T.insert_gap(cid, uuid.UUID(lin.me["id"]), "patient", "zh", "assistance_unavailable")
    tr = (await lin.get(f"/v1/calls/{cid}/transcript")).json()
    assert [x["state"] for x in tr["segments"]] == ["gap", "gap"]


async def test_M01_missing_credentials_are_explicit(monkeypatch):
    from kiro_api.config import Settings

    s = Settings(ai_mode="live", ai_provider="openai", openai_api_key="")
    ai = adapters.text_ai(s)
    assert "missing" in ai.detail.lower()
    with pytest.raises(adapters.AIUnavailable):
        await ai.translator.translate("你好", "zh", "en")
    with pytest.raises(adapters.AIUnavailable):
        await ai.drafter.draft({})
    mock = adapters.text_ai(Settings(ai_mode="mock"))
    assert mock.mode == "mock" and "Mock" in mock.detail


async def test_M01_draft_fails_visibly_without_provider(login):
    lin, aisha = await login("lin"), await login("aisha")
    conv = (await lin.get("/v1/conversations")).json()[0]
    from kiro_api.config import Settings
    adapters.set_override(adapters.text_ai(Settings(ai_mode="live", ai_provider="openai", openai_api_key="")))
    d = (await aisha.post(f"/v1/conversations/{conv['id']}/drafts", {})).json()
    from kiro_api import tasks
    await tasks.drain()
    d = (await aisha.get(f"/v1/drafts/{d['id']}")).json()
    assert d["status"] == "failed" and "ai_unavailable" in d["review_flags"] and d["staff_text"] == ""
    adapters.set_override(None)
    # Staff can always write manually.
    r = await aisha.post(f"/v1/conversations/{conv['id']}/messages", {"text": "I will check and reply shortly."})
    assert r.status_code == 200


async def test_sent_messages_are_immutable_in_database(login):
    from sqlalchemy import text

    from kiro_api.db import session_scope
    lin = await login("lin")
    conv = (await lin.get("/v1/conversations")).json()[0]
    m = (await lin.post(f"/v1/conversations/{conv['id']}/messages", {"text": "original"})).json()
    with pytest.raises(Exception):
        async with session_scope() as db:
            await db.execute(text("update chat_messages set text='tampered' where id=:i"), {"i": m["id"]})
    with pytest.raises(Exception):
        async with session_scope() as db:
            await db.execute(text("delete from chat_messages where id=:i"), {"i": m["id"]})
