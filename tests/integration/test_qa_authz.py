"""QA (Section 15): adversarial authorization probes, mostly from the patient side.

A02: guessing another patient's IDs must not reveal or change anything over HTTP, events, media tokens,
evidence retrieval, speech readout, callbacks, reminders, actions, record supersede and transcript correction.
Every out-of-scope request must get the SAME 404 body as a random (non-existent) ID, so existence is not leaked.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from conftest import allow_captions, mark_online
from kiro_api import tasks
from kiro_api.db import session_scope
from kiro_api.domain import transcripts as T

SGT = ZoneInfo("Asia/Singapore")
NOT_FOUND_CODES = {"not_found"}


def _d(days: int) -> str:
    return (datetime.now(SGT).date() + timedelta(days=days)).isoformat()


async def _conv(c) -> dict:
    return (await c.get("/v1/conversations")).json()[0]


async def _tan_world(login) -> dict:
    """Build one of every Tan-owned artifact using Tan / Nurse Ben (legitimate actors)."""
    tan, ben = await login("tan"), await login("ben")
    await mark_online("nurse.ben@demo.kiro")
    tconv = await _conv(tan)
    msg = (await tan.post(f"/v1/conversations/{tconv['id']}/messages", {"text": "Ben, how often do I take my medicine?"})).json()
    call = (await tan.post(f"/v1/conversations/{tconv['id']}/calls", {})).json()
    assert call["status"] == "ringing", call
    call = (await ben.post(f"/v1/calls/{call['id']}/accept", {"expected_version": call["version"]})).json()
    await allow_captions(call["id"], tan, ben)
    seg = await T.open_segment(uuid.UUID(call["id"]), uuid.UUID(tan.me["id"]), "patient", None, "en", "test")
    await T.finalize_segment(seg, "I take Medicine B at night.")
    draft = (await ben.post(f"/v1/conversations/{tconv['id']}/drafts", {"question_message_id": msg["id"]})).json()
    await tasks.drain()
    draft = (await ben.get(f"/v1/drafts/{draft['id']}")).json()
    assert draft["status"] == "needs_review", draft
    ctx = (await ben.get(f"/v1/patients/{tconv['patient_id']}/context")).json()
    fact = ctx["facts"][0]
    appt = ctx["appointments"][0]
    slot = next(s for s in (await ben.get(f"/v1/appointments/availability?conversation_id={tconv['id']}")).json()
                if s["available"])
    action = (await ben.post("/v1/action-proposals", {"conversation_id": tconv["id"], "tool": "reschedule",
                                                     "appointment_id": appt["id"], "slot_id": slot["id"],
                                                     "patient_confirmation_message_id": msg["id"]})).json()
    assert action["status"] == "proposed", action
    rem = (await ben.post("/v1/reminder-schedules", {"conversation_id": tconv["id"], "source_kind": "medication_instruction",
                                                     "source_id": fact["id"], "local_times": ["22:00"],
                                                     "start_date": _d(1), "end_date": _d(3)})).json()
    assert rem["status"] == "draft", rem
    rem2 = (await ben.post("/v1/reminder-schedules", {"conversation_id": tconv["id"], "source_kind": "appointment",
                                                      "source_id": appt["id"], "local_times": ["09:00"],
                                                      "start_date": _d(1), "end_date": _d(2)})).json()
    r = await ben.post(f"/v1/reminder-schedules/{rem2['id']}/approve",
                       {"expected_revision": rem2["revision"], "content_hash": rem2["content_hash"]})
    assert r.status_code == 200, r.text
    cb = (await tan.post(f"/v1/conversations/{tconv['id']}/callbacks", {"note": "call me"})).json()
    return dict(tan=tan, ben=ben, conv=tconv, msg=msg, call=call, seg=str(seg), draft=draft, fact=fact, appt=appt,
                slot=slot, action=action, rem=rem, rem_approved=rem2, cb=cb)


def _probes(w: dict) -> list[tuple[str, str, dict | None]]:
    c, call, d = w["conv"]["id"], w["call"]["id"], w["draft"]
    return [
        ("GET", f"/v1/conversations/{c}", None),
        ("GET", f"/v1/conversations/{c}/messages", None),
        ("POST", f"/v1/conversations/{c}/messages", {"text": "intrusion"}),
        ("GET", f"/v1/conversations/{c}/calls", None),
        ("POST", f"/v1/conversations/{c}/calls", {}),
        ("GET", f"/v1/conversations/{c}/callbacks", None),
        ("POST", f"/v1/conversations/{c}/callbacks", {"note": "x"}),
        ("POST", f"/v1/callbacks/{w['cb']['id']}/done", {}),
        ("GET", f"/v1/conversations/{c}/appointments", None),
        ("GET", f"/v1/conversations/{c}/reminder-schedules", None),
        ("POST", f"/v1/conversations/{c}/reminders-opt-out", {}),
        ("GET", f"/v1/calls/{call}", None),
        ("GET", f"/v1/calls/{call}/transcript", None),
        ("POST", f"/v1/calls/{call}/media-token", {}),
        ("POST", f"/v1/calls/{call}/transcription-consent", {"consent": False}),
        ("POST", f"/v1/calls/{call}/accept", {"expected_version": w["call"]["version"]}),
        ("POST", f"/v1/calls/{call}/decline", {"expected_version": w["call"]["version"]}),
        ("POST", f"/v1/calls/{call}/cancel", {}),
        ("POST", f"/v1/calls/{call}/end", {}),
        ("POST", f"/v1/calls/{call}/summary-drafts", {"interim": True}),
        ("PATCH", f"/v1/transcript-segments/{w['seg']}", {"expected_revision": 2, "text": "tampered", "reason": "x"}),
        ("GET", f"/v1/patients/{w['conv']['patient_id']}/context", None),
        ("POST", f"/v1/record-facts/{w['fact']['id']}/supersede", {"expected_version": w["fact"]["version"], "content": "x"}),
        ("GET", f"/v1/conversations/{c}/drafts", None),
        ("POST", f"/v1/conversations/{c}/drafts", {}),
        ("GET", f"/v1/drafts/{d['id']}", None),
        ("PATCH", f"/v1/drafts/{d['id']}", {"expected_revision": d["revision"], "staff_text": "tampered"}),
        ("POST", f"/v1/drafts/{d['id']}/reject", {"expected_revision": d["revision"], "reason": "x"}),
        ("POST", f"/v1/drafts/{d['id']}/approve-and-send",
         {"expected_revision": d["revision"], "content_hash": d["content_hash"], "idempotency_key": uuid.uuid4().hex}),
        ("GET", f"/v1/appointments/availability?conversation_id={c}", None),
        ("GET", f"/v1/conversations/{c}/action-proposals", None),
        ("POST", "/v1/action-proposals", {"conversation_id": c, "tool": "cancel", "appointment_id": w["appt"]["id"],
                                          "staff_attestation": "x"}),
        ("POST", f"/v1/action-proposals/{w['action']['id']}/approve-and-execute", {"expected_version": w["action"]["version"]}),
        ("POST", f"/v1/action-proposals/{w['action']['id']}/reconcile", {}),
        ("POST", f"/v1/action-proposals/{w['action']['id']}/reject", {}),
        ("POST", "/v1/reminder-schedules", {"conversation_id": c, "source_kind": "medication_instruction",
                                            "source_id": w["fact"]["id"], "local_times": ["08:00"],
                                            "start_date": "2030-01-07", "end_date": "2030-01-08"}),
        ("PATCH", f"/v1/reminder-schedules/{w['rem']['id']}", {"expected_revision": 1, "patient_text": "tampered"}),
        ("POST", f"/v1/reminder-schedules/{w['rem']['id']}/approve",
         {"expected_revision": w["rem"]["revision"], "content_hash": w["rem"]["content_hash"]}),
        ("POST", f"/v1/reminder-schedules/{w['rem_approved']['id']}/cancel", {}),
        ("POST", f"/v1/reminder-schedules/{w['rem_approved']['id']}/stop", {}),
        ("POST", f"/v1/messages/{w['msg']['id']}/speech", {}),
    ]


async def _send(client, method, path, body):
    if method == "GET":
        return await client.get(path)
    if method == "PATCH":
        return await client.patch(path, body)
    return await client.post(path, body)


async def _assert_world_untouched(w: dict) -> None:
    ben, tan = w["ben"], w["tan"]
    assert (await ben.get(f"/v1/calls/{w['call']['id']}")).json()["status"] == "accepted"
    d = (await ben.get(f"/v1/drafts/{w['draft']['id']}")).json()
    assert d["status"] == "needs_review" and d["revision"] == w["draft"]["revision"]
    acts = (await ben.get(f"/v1/conversations/{w['conv']['id']}/action-proposals")).json()
    assert len(acts) == 1 and acts[0]["status"] == "proposed"
    rems = {r["id"]: r for r in (await ben.get(f"/v1/conversations/{w['conv']['id']}/reminder-schedules")).json()}
    assert rems[w["rem"]["id"]]["status"] == "draft" and rems[w["rem"]["id"]]["revision"] == 1
    assert rems[w["rem_approved"]["id"]]["status"] == "approved"
    ctx = (await ben.get(f"/v1/patients/{w['conv']['patient_id']}/context")).json()
    assert [f["version"] for f in ctx["facts"]] == [w["fact"]["version"]]
    tr = (await ben.get(f"/v1/calls/{w['call']['id']}/transcript")).json()
    assert tr["segments"][0]["text"] == "I take Medicine B at night."
    msgs = (await tan.get(f"/v1/conversations/{w['conv']['id']}/messages")).json()["items"]
    assert not any("intrusion" in m["text"] for m in msgs)
    cbs = (await ben.get(f"/v1/conversations/{w['conv']['id']}/callbacks")).json()
    assert len(cbs) == 1 and cbs[0]["status"] == "open"


@pytest.mark.parametrize("who", ["lin", "aisha"])
async def test_out_of_scope_actor_gets_uniform_404_everywhere(login, who):
    """Lin (other patient) and Aisha (nurse assigned only to Lin) probe every Tan-owned resource."""
    w = await _tan_world(login)
    attacker = await login(who)
    tan_secrets = ("Medicine B", "Ben, how often", "Mr Tan", "Medication review")
    failures = []
    for method, path, body in _probes(w):
        r = await _send(attacker, method, path, body)
        ok = r.status_code == 404 and r.json()["error"]["code"] in NOT_FOUND_CODES
        leaked = [s for s in tan_secrets if s in r.text]
        if not ok or leaked:
            failures.append((method, path, r.status_code, r.text[:160], leaked))
    assert not failures, failures
    await _assert_world_untouched(w)


async def test_404_body_identical_for_foreign_and_random_ids(login):
    """No existence oracle: a real-but-foreign id answers exactly like a random id."""
    w = await _tan_world(login)
    aisha = await login("aisha")
    rnd = str(uuid.uuid4())
    pairs = [
        ("GET", "/v1/calls/{}", w["call"]["id"]),
        ("GET", "/v1/drafts/{}", w["draft"]["id"]),
        ("GET", "/v1/patients/{}/context", w["conv"]["patient_id"]),
        ("POST", "/v1/messages/{}/speech", w["msg"]["id"]),
        ("POST", "/v1/callbacks/{}/done", w["cb"]["id"]),
        ("POST", "/v1/reminder-schedules/{}/stop", w["rem_approved"]["id"]),
        ("POST", "/v1/action-proposals/{}/reconcile", w["action"]["id"]),
    ]
    diffs = []
    for method, tpl, real in pairs:
        a = await _send(aisha, method, tpl.format(real), {})
        b = await _send(aisha, method, tpl.format(rnd), {})
        if (a.status_code, a.json()) != (b.status_code, b.json()):
            diffs.append((tpl, a.json()["error"]["message"], b.json()["error"]["message"]))
    assert not diffs, diffs


async def test_doctor_assigned_to_both_cannot_mix_patients(login):
    """Dr Chen can see both patients, but cross-conversation references must still be refused."""
    lin, tan, chen = await login("lin"), await login("tan"), await login("chen")
    lconv, tconv = await _conv(lin), await _conv(tan)
    tmsg = (await tan.post(f"/v1/conversations/{tconv['id']}/messages", {"text": "Yes, Thursday is fine."})).json()
    # Cross-conversation question_message_id.
    r = await chen.post(f"/v1/conversations/{lconv['id']}/drafts", {"question_message_id": tmsg["id"]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_question"
    # Cross-conversation patient_confirmation_message_id.
    lappt = (await chen.get(f"/v1/patients/{lconv['patient_id']}/context")).json()["appointments"][0]
    tappt = (await chen.get(f"/v1/patients/{tconv['patient_id']}/context")).json()["appointments"][0]
    slot = next(s for s in (await chen.get(f"/v1/appointments/availability?conversation_id={lconv['id']}")).json()
                if s["available"])
    r = await chen.post("/v1/action-proposals", {"conversation_id": lconv["id"], "tool": "reschedule",
                                                 "appointment_id": lappt["id"], "slot_id": slot["id"],
                                                 "patient_confirmation_message_id": tmsg["id"]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_confirmation"
    # Another patient's appointment in this patient's conversation.
    r = await chen.post("/v1/action-proposals", {"conversation_id": lconv["id"], "tool": "cancel",
                                                 "appointment_id": tappt["id"], "staff_attestation": "agreed"})
    assert r.status_code == 422
    # Another patient's medication fact as a reminder source.
    tfact = (await chen.get(f"/v1/patients/{tconv['patient_id']}/context")).json()["facts"][0]
    r = await chen.post("/v1/reminder-schedules", {"conversation_id": lconv["id"], "source_kind": "medication_instruction",
                                                   "source_id": tfact["id"], "local_times": ["08:00"],
                                                   "start_date": date.today().isoformat(),
                                                   "end_date": date.today().isoformat()})
    assert r.status_code == 422
    # A system/approved message is not a patient confirmation either.
    nurse_seed = (await lin.get(f"/v1/conversations/{lconv['id']}/messages")).json()["items"][0]
    r = await chen.post("/v1/action-proposals", {"conversation_id": lconv["id"], "tool": "cancel",
                                                 "appointment_id": lappt["id"],
                                                 "patient_confirmation_message_id": nurse_seed["id"]})
    assert r.status_code == 422


async def test_callback_call_id_must_belong_to_conversation(login):
    w = await _tan_world(login)
    lin = await login("lin")
    lconv = await _conv(lin)
    foreign = await lin.post(f"/v1/conversations/{lconv['id']}/callbacks", {"note": "x", "call_id": w["call"]["id"]})
    random_ = await lin.post(f"/v1/conversations/{lconv['id']}/callbacks", {"note": "x", "call_id": str(uuid.uuid4())})
    assert foreign.status_code in (404, 422), foreign.text
    assert (foreign.status_code, foreign.json()) == (random_.status_code, random_.json())


async def test_patient_denied_staff_and_demo_endpoints(login):
    lin, aisha = await login("lin"), await login("aisha")
    lconv = await _conv(lin)
    for method, path, body in [
        ("POST", "/v1/demo/clock", {"mode": "offset", "seconds": 999999}),
        ("POST", "/v1/demo/run-scheduler", {}),
        ("POST", "/v1/demo/faults", {"asr": True}),
        ("GET", "/v1/demo/faults", None),
        ("POST", "/v1/demo/reset-kiro-memory", {}),
        ("POST", "/v1/reminder-schedules", {"conversation_id": lconv["id"], "source_kind": "appointment",
                                            "source_id": str(uuid.uuid4()), "local_times": ["08:00"],
                                            "start_date": "2030-01-01", "end_date": "2030-01-02"}),
        ("POST", f"/v1/calls/{uuid.uuid4()}/summary-drafts", {"interim": True}),
        ("POST", "/v1/action-proposals", {"conversation_id": lconv["id"], "tool": "cancel", "staff_attestation": "x"}),
    ]:
        r = await _send(lin, method, path, body)
        assert r.status_code == 404, (path, r.status_code, r.text)
    # Clock untouched by the patient's attempt.
    st = (await aisha.get("/v1/status")).json()
    assert st["clock"].get("mode") == "real"


async def test_staff_event_subscription_scoped_to_assignment(login):
    from kiro_api import ws as wsmod
    from kiro_api.auth import accessible_conversation_ids
    from kiro_api.models import User

    w = await _tan_world(login)
    aisha = await login("aisha")
    async with session_scope() as db:
        user = await db.get(User, uuid.UUID(aisha.me["id"]))
        ids = set(await accessible_conversation_ids(db, user))
    assert uuid.UUID(w["conv"]["id"]) not in ids

    class FakeWS:
        pass

    conn = wsmod.Conn(FakeWS(), user, uuid.uuid4(), ids)
    await wsmod._subscribe(conn, {w["conv"]["id"]: 0, "not-a-uuid": 0, str(uuid.uuid4()): "x"})
    assert conn.queue.empty() and not conn.subscribed


async def test_speech_readout_only_for_reviewed_messages(login):
    lin = await login("lin")
    lconv = await _conv(lin)
    m = (await lin.post(f"/v1/conversations/{lconv['id']}/messages", {"text": "你好"})).json()
    r = await lin.post(f"/v1/messages/{m['id']}/speech")
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_speakable"
