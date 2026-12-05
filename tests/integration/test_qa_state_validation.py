"""QA (Section 15): call state machine abuse, input validation, and error-body leaks."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from conftest import mark_online
from kiro_api import tasks
from kiro_api.core import set_state
from kiro_api.db import session_scope

SGT = ZoneInfo("Asia/Singapore")


async def _conv(c) -> dict:
    return (await c.get("/v1/conversations")).json()[0]


async def _ringing(login):
    lin, aisha = await login("lin"), await login("aisha")
    await mark_online("nurse.aisha@demo.kiro")
    conv = await _conv(lin)
    call = (await lin.post(f"/v1/conversations/{conv['id']}/calls", {})).json()
    assert call["status"] == "ringing"
    return lin, aisha, conv, call


# ---------------------------------------------------------------- calls


async def test_call_role_restricted_transitions(login):
    lin, aisha, conv, call = await _ringing(login)
    cid = call["id"]
    # Callee cannot cancel; caller cannot decline/accept.
    assert (await aisha.post(f"/v1/calls/{cid}/cancel")).status_code == 403
    assert (await lin.post(f"/v1/calls/{cid}/decline", {"expected_version": call["version"]})).status_code == 403
    assert (await lin.post(f"/v1/calls/{cid}/accept", {"expected_version": call["version"]})).status_code == 403
    # A second call while one is open is refused, also concurrently (unique open-call index).
    rs = await asyncio.gather(*[lin.post(f"/v1/conversations/{conv['id']}/calls", {}) for _ in range(3)])
    assert all(r.status_code == 409 for r in rs)
    assert (await lin.get(f"/v1/calls/{cid}")).json()["status"] == "ringing"


async def test_concurrent_first_calls_create_one_open_call(login):
    lin, aisha = await login("lin"), await login("aisha")
    await mark_online("nurse.aisha@demo.kiro")
    conv = await _conv(lin)
    rs = await asyncio.gather(*[lin.post(f"/v1/conversations/{conv['id']}/calls", {}) for _ in range(4)])
    assert sorted(r.status_code for r in rs) == [200, 409, 409, 409], [r.text for r in rs]
    calls = (await aisha.get(f"/v1/conversations/{conv['id']}/calls")).json()
    assert len([c for c in calls if c["status"] == "ringing"]) == 1


async def test_ended_call_is_terminal_for_every_operation(login):
    lin, aisha, conv, call = await _ringing(login)
    cid = call["id"]
    call = (await aisha.post(f"/v1/calls/{cid}/accept", {"expected_version": call["version"]})).json()
    e1 = (await lin.post(f"/v1/calls/{cid}/end")).json()
    e2 = (await aisha.post(f"/v1/calls/{cid}/end")).json()
    assert e1["status"] == e2["status"] == "ended" and e1["version"] == e2["version"]
    assert e1["end_reason"] == "ended_by_patient"
    assert (await aisha.post(f"/v1/calls/{cid}/accept", {"expected_version": e1["version"]})).status_code == 409
    assert (await aisha.post(f"/v1/calls/{cid}/decline", {"expected_version": e1["version"]})).status_code == 409
    assert (await lin.post(f"/v1/calls/{cid}/cancel")).json()["status"] == "ended"  # idempotent, no change
    for who in (lin, aisha):
        assert (await who.post(f"/v1/calls/{cid}/media-token")).status_code == 409
        assert (await who.post(f"/v1/calls/{cid}/transcription-consent", {"consent": True})).status_code == 409
    final = (await lin.get(f"/v1/calls/{cid}")).json()
    assert final["status"] == "ended" and final["version"] == e1["version"]
    # A new call can now be placed.
    assert (await lin.post(f"/v1/conversations/{conv['id']}/calls", {})).json()["status"] == "ringing"


async def test_declined_and_cancelled_calls_cannot_be_revived(login):
    lin, aisha, conv, call = await _ringing(login)
    r = await lin.post(f"/v1/calls/{call['id']}/cancel")
    assert r.json()["status"] == "cancelled"
    assert (await aisha.post(f"/v1/calls/{call['id']}/accept", {"expected_version": r.json()["version"]})).status_code == 409
    assert (await lin.post(f"/v1/calls/{call['id']}/media-token")).status_code == 409
    call2 = (await lin.post(f"/v1/conversations/{conv['id']}/calls", {})).json()
    d = (await aisha.post(f"/v1/calls/{call2['id']}/decline", {"expected_version": call2["version"]})).json()
    assert d["status"] == "declined"
    assert (await aisha.post(f"/v1/calls/{call2['id']}/accept", {"expected_version": d["version"]})).status_code == 409
    assert (await lin.post(f"/v1/calls/{call2['id']}/cancel")).json()["status"] == "declined"
    # Summaries of never-connected calls are refused.
    assert (await aisha.post(f"/v1/calls/{call2['id']}/summary-drafts", {"interim": True})).status_code == 409


async def test_stale_expected_version_rejected_on_accept(login):
    lin, aisha, conv, call = await _ringing(login)
    r = await aisha.post(f"/v1/calls/{call['id']}/accept", {"expected_version": call["version"] - 1})
    assert r.status_code == 409
    assert (await lin.get(f"/v1/calls/{call['id']}")).json()["status"] == "ringing"


# ---------------------------------------------------------------- input validation


async def test_message_input_limits(login):
    lin = await login("lin")
    conv = await _conv(lin)
    r = await lin.post(f"/v1/conversations/{conv['id']}/messages", {"text": "x" * 4001})
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_input"
    r = await lin.post(f"/v1/conversations/{conv['id']}/messages", {"text": ""})
    assert r.status_code == 422
    r = await lin.post(f"/v1/conversations/{conv['id']}/messages", {"text": "hi", "client_id": "c" * 65})
    assert r.status_code == 422
    # Bad UUIDs in path and body: 422, no internals.
    for path in ("/v1/conversations/not-a-uuid/messages", "/v1/calls/1/transcript", "/v1/drafts/%27%20or%201=1"):
        r = await lin.get(path)
        assert r.status_code in (404, 422), path
        assert "Traceback" not in r.text and "sqlalchemy" not in r.text.lower()


async def test_whitespace_only_message_rejected(login):
    lin = await login("lin")
    conv = await _conv(lin)
    r = await lin.post(f"/v1/conversations/{conv['id']}/messages", {"text": "   \n\t "})
    assert r.status_code == 422


async def test_message_language_code_validated(login):
    lin = await login("lin")
    conv = await _conv(lin)
    r = await lin.post(f"/v1/conversations/{conv['id']}/messages", {"text": "hello", "language": "x" * 40})
    assert r.status_code == 422


async def test_messages_limit_bounded(login):
    lin = await login("lin")
    conv = await _conv(lin)
    r = await lin.get(f"/v1/conversations/{conv['id']}/messages?limit=-5")
    assert r.status_code == 422


async def _reminder_ctx(login):
    lin, aisha = await login("lin"), await login("aisha")
    conv = await _conv(lin)
    async with session_scope() as db:
        await set_state(db, "clock", {"mode": "fixed", "at": datetime(2030, 1, 6, 12, 0, tzinfo=SGT).isoformat()})
    ctx = (await aisha.get(f"/v1/patients/{conv['patient_id']}/context")).json()
    return lin, aisha, conv, ctx


def _rem(conv, source_id, kind="medication_instruction", times=("08:30",), start="2030-01-07", end="2030-01-09"):
    return {"conversation_id": conv["id"], "source_kind": kind, "source_id": source_id, "local_times": list(times),
            "start_date": start, "end_date": end}


async def test_reminder_source_and_range_validation(login):
    lin, aisha, conv, ctx = await _reminder_ctx(login)
    active = next(f for f in ctx["facts"] if f["fact_key"] == "med-demo-a" and f["status"] == "active")
    superseded = next(f for f in ctx["facts"] if f["fact_key"] == "med-demo-a" and f["status"] == "superseded")
    patient_reported = next(f for f in ctx["facts"] if f["provenance"] == "patient_reported")
    condition = next(f for f in ctx["facts"] if f["fact_type"] == "condition")
    cases = [
        _rem(conv, superseded["id"]),
        _rem(conv, patient_reported["id"]),
        _rem(conv, condition["id"]),
        _rem(conv, active["id"], kind="appointment"),  # kind/source mismatch
        _rem(conv, str(uuid.uuid4())),
        _rem(conv, active["id"], start="2030-01-09", end="2030-01-07"),  # end < start
        _rem(conv, active["id"], start="2030-01-01", end="2030-06-01"),  # > 92 days
        _rem(conv, active["id"], times=()),
        _rem(conv, active["id"], times=("8:30",)),
        _rem(conv, active["id"], times=("08:30",) * 7),
        _rem(conv, active["id"], start="not-a-date"),
    ]
    for body in cases:
        r = await aisha.post("/v1/reminder-schedules", body)
        assert r.status_code == 422, (body, r.status_code, r.text)
    # Edit cannot widen the range past the limit or invert it.
    ok = (await aisha.post("/v1/reminder-schedules", _rem(conv, active["id"]))).json()
    for patch in ({"end_date": "2030-09-01"}, {"start_date": "2030-02-01"}):
        r = await aisha.patch(f"/v1/reminder-schedules/{ok['id']}", {"expected_revision": ok["revision"], **patch})
        assert r.status_code == 422, (patch, r.text)
    cur = (await aisha.get(f"/v1/conversations/{conv['id']}/reminder-schedules")).json()[0]
    assert cur["revision"] == 1 and cur["end_date"] == "2030-01-09"


async def test_reminder_from_cancelled_appointment_refused(login):
    lin, aisha = await login("lin"), await login("aisha")
    conv = await _conv(lin)
    appt = (await aisha.get(f"/v1/patients/{conv['patient_id']}/context")).json()["appointments"][0]
    a = (await aisha.post("/v1/action-proposals", {"conversation_id": conv["id"], "tool": "cancel",
                                                   "appointment_id": appt["id"], "staff_attestation": "Agreed"})).json()
    assert (await aisha.post(f"/v1/action-proposals/{a['id']}/approve-and-execute",
                             {"expected_version": a["version"]})).json()["status"] == "succeeded"
    today = datetime.now(SGT).date()
    r = await aisha.post("/v1/reminder-schedules", _rem(conv, appt["id"], kind="appointment", times=("09:00",),
                                                        start=today.isoformat(),
                                                        end=(today + timedelta(days=2)).isoformat()))
    assert r.status_code == 422


async def test_reminder_malformed_time_on_create_is_422(login):
    lin, aisha, conv, ctx = await _reminder_ctx(login)
    active = next(f for f in ctx["facts"] if f["fact_key"] == "med-demo-a" and f["status"] == "active")
    r = await aisha.post("/v1/reminder-schedules", _rem(conv, active["id"], times=("25:99",)))
    assert r.status_code == 422


async def test_reminder_malformed_time_on_edit_is_422(login):
    lin, aisha, conv, ctx = await _reminder_ctx(login)
    active = next(f for f in ctx["facts"] if f["fact_key"] == "med-demo-a" and f["status"] == "active")
    rem = (await aisha.post("/v1/reminder-schedules", _rem(conv, active["id"]))).json()
    bad = await aisha.patch(f"/v1/reminder-schedules/{rem['id']}", {"expected_revision": 1, "local_times": ["25:99"]})
    empty = await aisha.patch(f"/v1/reminder-schedules/{rem['id']}", {"expected_revision": 1, "local_times": []})
    assert bad.status_code == 422 and empty.status_code == 422


async def test_availability_days_bounded(login):
    lin, aisha = await login("lin"), await login("aisha")
    conv = await _conv(lin)
    r = await aisha.get(f"/v1/appointments/availability?conversation_id={conv['id']}&days=999999999")
    assert r.status_code == 422


async def test_oversized_staff_inputs_rejected(login):
    lin, aisha = await login("lin"), await login("aisha")
    conv = await _conv(lin)
    r = await aisha.post(f"/v1/conversations/{conv['id']}/drafts", {"instruction": "x" * 501})
    assert r.status_code == 422
    r = await lin.post(f"/v1/conversations/{conv['id']}/callbacks", {"note": "x" * 1001})
    assert r.status_code == 422
    r = await aisha.post("/v1/action-proposals", {"conversation_id": conv["id"], "tool": "delete_everything",
                                                  "staff_attestation": "x"})
    assert r.status_code == 422
    await tasks.drain()


# ---------------------------------------------------------------- leaks


async def test_speech_error_has_no_provider_diagnostics_for_patient(login):
    """Regression guard: the 503 must not carry the raw adapter reason (fixed in routers/misc.py during this QA pass)."""
    lin, aisha = await login("lin"), await login("aisha")
    conv = await _conv(lin)
    q = (await lin.post(f"/v1/conversations/{conv['id']}/messages", {"text": "我的药一天吃几次？"})).json()
    d = (await aisha.post(f"/v1/conversations/{conv['id']}/drafts", {"question_message_id": q["id"]})).json()
    await tasks.drain()
    d = (await aisha.get(f"/v1/drafts/{d['id']}")).json()
    await aisha.post(f"/v1/drafts/{d['id']}/approve-and-send", {
        "expected_revision": d["revision"], "content_hash": d["content_hash"], "idempotency_key": uuid.uuid4().hex})
    await tasks.drain()
    from kiro_api.domain.delivery import dispatch_pending
    await dispatch_pending()
    msg = next(m for m in (await lin.get(f"/v1/conversations/{conv['id']}/messages")).json()["items"]
               if m["origin"] == "approved_reply")
    r = await lin.post(f"/v1/messages/{msg['id']}/speech")
    assert r.status_code == 503
    err = r.json()["error"]
    assert set(err) == {"code", "message"}, err
    for word in ("mock", "TTS", "OPENAI", "provider", "Error"):
        assert word not in err["message"]


async def test_status_for_patient_has_no_provider_diagnostics(login):
    lin, aisha = await login("lin"), await login("aisha")
    p, s = (await lin.get("/v1/status")).json(), (await aisha.get("/v1/status")).json()
    assert p["ai_detail"] == "" and p["transcription_model"] is None and p["text_model"] is None
    assert s["ai_detail"] != ""  # staff do see diagnostics
    assert "gpt" not in str(p).lower() and "openai" not in str(p).lower()


async def test_error_bodies_have_stable_shape_and_no_internals(login):
    lin, aisha = await login("lin"), await login("aisha")
    conv = await _conv(lin)
    probes = [
        await lin.get(f"/v1/calls/{uuid.uuid4()}"),
        await lin.post(f"/v1/calls/{uuid.uuid4()}/accept", {"expected_version": "NaN"}),
        await lin.post(f"/v1/conversations/{conv['id']}/messages", {"text": None}),
        await aisha.post(f"/v1/drafts/{uuid.uuid4()}/approve-and-send", {"expected_revision": 1, "content_hash": "x",
                                                                         "idempotency_key": "short"}),
        await aisha.post("/v1/record-facts/" + str(uuid.uuid4()) + "/supersede", {"expected_version": 1, "content": "x"}),
    ]
    for r in probes:
        body = r.json()
        assert set(body) == {"error"} and {"code", "message"} <= set(body["error"]), body
        low = r.text.lower()
        assert "traceback" not in low and "sqlalchemy" not in low and "asyncpg" not in low and "file \"" not in low


async def test_forged_media_token_cannot_activate_call(login):
    """Forged/tampered media tokens must be rejected and non-participants cannot end or join someone else's call."""
    from kiro_api.rtc import verify_media_token

    lin, aisha, conv, call = await _ringing(login)
    call = (await aisha.post(f"/v1/calls/{call['id']}/accept", {"expected_version": call["version"]})).json()
    tok = (await lin.post(f"/v1/calls/{call['id']}/media-token")).json()["token"]
    body, sig = tok.split(".", 1)
    assert verify_media_token("") is None
    assert verify_media_token("nonsense.token") is None
    assert verify_media_token(f"{body}.{'A' * len(sig)}") is None
    st = (await lin.get(f"/v1/calls/{call['id']}")).json()
    assert st["status"] == "accepted" and not st["callee_in_room"]
    # Assigned staff who is not a participant cannot end or join someone else's call.
    chen = await login("chen")
    assert (await chen.post(f"/v1/calls/{call['id']}/end")).status_code == 404
    assert (await chen.post(f"/v1/calls/{call['id']}/media-token")).status_code == 404
    assert (await lin.get(f"/v1/calls/{call['id']}")).json()["status"] == "accepted"
