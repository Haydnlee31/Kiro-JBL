"""Kiro Companion (Amendment A): opt-in, safety rules before the model, reply guard after it, staff-only alerts,
check-ins confirmed by the patient, in-app nudges only, memory opt-in, and access control."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from kiro_api.ai import companion as AC
from kiro_api.ai.companion import BrainResult
from kiro_api.ai.safety import critical_items, guard_reply, screen_patient_text
from kiro_api.core import set_state
from kiro_api.db import session_scope
from kiro_api.domain import companion as C
from kiro_api.models import CheckIn, CompanionAlert, Event, Patient

SG = ZoneInfo("Asia/Singapore")


async def _fixed_clock(y, mo, d, h, mi=0):
    async with session_scope() as db:
        await set_state(db, "clock", {"mode": "fixed", "at": datetime(y, mo, d, h, mi, tzinfo=SG).isoformat()})


async def _enable(lin, **kw):
    r = await lin.patch("/v1/companion/profile", {"enabled": True, "acknowledge_ai": True, **kw})
    assert r.status_code == 200, r.text
    return r.json()


async def test_ending_companion_retires_its_voice_socket(login, drain):
    from kiro_api.rtc import rtc_hub

    patient = await login("lin")
    await _enable(patient)
    data = (await patient.post("/v1/companion/sessions", {"mode": "voice"})).json()
    room = data["media"]["room"]
    session = data["session"]["id"]
    socket = AsyncMock()
    rtc_hub.companion[room] = {socket}
    try:
        assert (await patient.post(f"/v1/companion/sessions/{session}/end")).status_code == 200
        await drain()
        socket.close.assert_awaited_once_with(code=1000, reason="room_closed")
        assert room not in rtc_hub.companion
    finally:
        rtc_hub.companion.pop(room, None)


class ScriptedBrain:
    """Deterministic brain returning a fixed result (tests the application's handling of model output)."""

    name = "scripted"

    def __init__(self, result: BrainResult):
        self.result = result
        self.calls = 0

    async def respond(self, ctx):
        self.calls += 1
        self.ctx = ctx
        return self.result


@pytest.fixture(autouse=True)
def _reset_brain():
    AC.set_brain_override(None)
    yield
    AC.set_brain_override(None)


# ---------------------------------------------------------------- pure rules


@pytest.mark.parametrize("text,cat", [
    ("I fell down in the bathroom this morning", "fall"),
    ("我昨天在厨房摔倒了", "fall"),
    ("I have chest pain", "medical_emergency"),
    ("我喘不过气", "medical_emergency"),
    ("I don't want to live anymore", "self_harm"),
    ("我觉得活着没意思", "self_harm"),
    ("I think I took a double dose", "medication_problem"),
    ("I didn't fall, don't worry", None),
    ("我今天没有摔倒", None),
    ("The weather is lovely today", None),
])
def test_safety_screen(text, cat):
    hit = screen_patient_text(text)
    assert (hit.category if hit else None) == cat


def test_reply_guard_blocks_unapproved_dose_advice():
    approved = ["Medicine A: Take 1 tablet twice a day, after breakfast and after dinner.",
                "药品A：每天两次，每次1粒，早餐后和晚餐后吃。"]
    assert guard_reply("Your clinic says take 1 tablet twice a day.", approved) is None
    assert guard_reply("每次1粒，早餐后吃。", approved) is None
    assert guard_reply("You can take 2 tablets now to catch up.", approved) == "dose_not_in_approved_text"
    assert guard_reply("You could skip the medicine today.", approved) == "medication_advice"
    assert guard_reply("先停药吧。", approved) == "medication_advice"


def test_readback_items():
    assert critical_items("我想把下个星期二的复诊改到星期四下午三点，可以吗？", "zh") == ["下个星期二", "星期四", "下午三点"]
    assert critical_items("Thursday at 3 pm works. Take 1 tablet of Medicine A.", "en") == [
        "Thursday", "3 pm", "1 tablet", "Medicine A"]
    assert critical_items("Hello, how are you today?", "en") == []
    assert critical_items("Don't worry.", "en") == []


# ---------------------------------------------------------------- opt-in & sessions


async def test_companion_is_opt_in_and_requires_ai_acknowledgement(login):
    lin = await login("lin")
    home = (await lin.get("/v1/companion")).json()
    assert home["profile"]["enabled"] is False
    r = await lin.post("/v1/companion/sessions", {"mode": "text"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "companion_not_enabled"
    r = await lin.patch("/v1/companion/profile", {"enabled": True})
    assert r.status_code == 422 and r.json()["error"]["code"] == "acknowledgement_required"
    prof = await _enable(lin)
    assert prof["enabled"] and prof["consented_at"]


async def test_session_opener_discloses_ai_and_mock_checkin_flow(login):
    lin = await login("lin")
    await _enable(lin)
    d = (await lin.post("/v1/companion/sessions", {"mode": "text"})).json()
    sid = d["session"]["id"]
    assert d["turns"][0]["kind"] == "opener" and "不是护士" in d["turns"][0]["text"]  # Lin prefers Mandarin
    # one active session per patient: a second start returns the same session
    again = (await lin.post("/v1/companion/sessions", {"mode": "text"})).json()
    assert again["session"]["id"] == sid
    r = (await lin.post(f"/v1/companion/sessions/{sid}/messages", {"text": "我今天很开心，吃了早餐"})).json()
    assert r["kiro_turn"]["role"] == "kiro" and r["kiro_turn"]["kind"] == "chat"
    assert r["checkin"]["mood"] == 5 and r["checkin"]["appetite"] == "normal"
    assert r["checkin"]["status"] == "in_progress"
    assert r["checkin"]["highlights"] == []  # staff notes never in patient payloads
    # the patient confirms (and can correct) what Kiro noted
    c = (await lin.post(f"/v1/checkins/{r['checkin']['id']}/confirm",
                        {"expected_version": r["checkin"]["version"], "sleep": "ok"})).json()
    assert c["status"] == "confirmed" and c["sleep"] == "ok" and c["mood"] == 5
    stale = await lin.post(f"/v1/checkins/{c['id']}/confirm", {"expected_version": 1})
    assert stale.status_code == 409
    ended = (await lin.post(f"/v1/companion/sessions/{sid}/end")).json()
    assert ended["status"] == "ended"
    r = await lin.post(f"/v1/companion/sessions/{sid}/messages", {"text": "hello"})
    assert r.status_code == 409
    assert (await lin.get("/v1/companion")).json()["streak_days"] == 1


# ---------------------------------------------------------------- safety: rules before the model


async def test_urgent_rule_bypasses_model_and_alerts_staff_only(login):
    lin, aisha = await login("lin"), await login("aisha")
    await _enable(lin)
    brain = ScriptedBrain(BrainResult("Oh dear, that sounds nice!"))
    AC.set_brain_override(brain)
    sid = (await lin.post("/v1/companion/sessions", {"mode": "text"})).json()["session"]["id"]
    r = (await lin.post(f"/v1/companion/sessions/{sid}/messages", {"text": "我刚才在浴室摔倒了，起不来"})).json()
    assert brain.calls == 0  # the model never saw it
    k = r["kiro_turn"]
    assert k["kind"] == "safety" and k["risk_level"] == "urgent" and k["suggest_nurse"]
    assert "995" in k["text"]
    assert r["session"]["escalated"]
    wb = (await aisha.get(f"/v1/patients/{lin.me['patient_id']}/wellbeing")).json()
    alert = wb["alerts"][0]
    assert alert["severity"] == "urgent" and alert["kind"] == "fall" and alert["source"] == "rule"
    assert alert["quote"] == "我刚才在浴室摔倒了，起不来"
    conv = next(c for c in (await aisha.get("/v1/conversations")).json() if c["patient"]["display_name"] == "Mdm Lin")
    assert conv["urgent_alerts"] == 1
    assert (await lin.get("/v1/conversations")).json()[0]["urgent_alerts"] == 0  # never shown to patients
    async with session_scope() as db:
        evs = (await db.execute(select(Event).where(Event.type == "companion.alert.updated"))).scalars().all()
    assert evs and all(e.audience == "staff" for e in evs)
    # acknowledge with version check
    a = (await aisha.post(f"/v1/companion-alerts/{alert['id']}/acknowledge", {"expected_version": alert["version"]})).json()
    assert a["status"] == "acknowledged"
    assert (await aisha.post(f"/v1/companion-alerts/{alert['id']}/acknowledge", {"expected_version": a["version"]})).status_code == 409
    assert (await aisha.post(f"/v1/companion-alerts/{alert['id']}/resolve", {"expected_version": a["version"]})).json()["status"] == "resolved"


async def test_model_urgent_risk_gets_fixed_reply(login):
    lin = await login("lin")
    await _enable(lin)
    AC.set_brain_override(ScriptedBrain(BrainResult("Please rest.", risk_level="urgent", risk_category="medical_emergency",
                                                    risk_reason="Patient describes sudden weakness on one side.")))
    sid = (await lin.post("/v1/companion/sessions", {"mode": "text"})).json()["session"]["id"]
    r = (await lin.post(f"/v1/companion/sessions/{sid}/messages", {"text": "我的左手突然没力气"})).json()
    assert r["kiro_turn"]["kind"] == "safety" and "995" in r["kiro_turn"]["text"]
    assert "Please rest" not in r["kiro_turn"]["text"]
    async with session_scope() as db:
        a = (await db.execute(select(CompanionAlert))).scalar_one()
    assert a.severity == "urgent" and a.source == "model"


async def test_guard_replaces_medication_advice_and_flags_for_review(login):
    lin = await login("lin")
    await _enable(lin)
    AC.set_brain_override(ScriptedBrain(BrainResult("You forgot this morning, so take 2 tablets tonight to catch up.")))
    sid = (await lin.post("/v1/companion/sessions", {"mode": "text"})).json()["session"]["id"]
    r = (await lin.post(f"/v1/companion/sessions/{sid}/messages", {"text": "我今天早上忘了吃药"})).json()
    k = r["kiro_turn"]
    assert k["kind"] == "guarded" and "2 tablets" not in k["text"] and k["suggest_nurse"]
    async with session_scope() as db:
        a = (await db.execute(select(CompanionAlert))).scalar_one()
    assert a.severity == "review"


async def test_brain_context_contains_only_approved_instructions_and_no_other_patient(login):
    lin = await login("lin")
    await _enable(lin)
    brain = ScriptedBrain(BrainResult("好的。"))
    AC.set_brain_override(brain)
    sid = (await lin.post("/v1/companion/sessions", {"mode": "text"})).json()["session"]["id"]
    await lin.post(f"/v1/companion/sessions/{sid}/messages", {"text": "药品A怎么吃？"})
    instr = " ".join(brain.ctx["approved_medication_instructions"])
    assert "twice a day" in instr and "once a day" not in instr  # superseded v1 excluded
    assert "Medicine B" not in instr  # Tan's record never leaks
    assert brain.ctx["memories"] == [] and brain.ctx["memory_enabled"] is False


async def test_provider_outage_is_explicit(login):
    from kiro_api.ai.companion import UnavailableBrain

    lin = await login("lin")
    await _enable(lin)
    AC.set_brain_override(UnavailableBrain("down"))
    sid = (await lin.post("/v1/companion/sessions", {"mode": "text"})).json()["session"]["id"]
    r = (await lin.post(f"/v1/companion/sessions/{sid}/messages", {"text": "你好"})).json()
    assert r["kiro_turn"]["kind"] == "unavailable" and "呼叫护士" in r["kiro_turn"]["text"]


# ---------------------------------------------------------------- memory opt-in


async def test_memories_only_when_opted_in_and_deletable(login):
    lin = await login("lin")
    await _enable(lin)
    brain = ScriptedBrain(BrainResult("真好！", remember=["孙女叫美美，在墨尔本读书"]))
    AC.set_brain_override(brain)
    sid = (await lin.post("/v1/companion/sessions", {"mode": "text"})).json()["session"]["id"]
    await lin.post(f"/v1/companion/sessions/{sid}/messages", {"text": "我孙女美美在墨尔本读书"})
    assert (await lin.get("/v1/companion/memories")).json() == []  # memory off by default
    await lin.patch("/v1/companion/profile", {"memory_enabled": True})
    await lin.post(f"/v1/companion/sessions/{sid}/messages", {"text": "我孙女美美在墨尔本读书"})
    mems = (await lin.get("/v1/companion/memories")).json()
    assert [m["text"] for m in mems] == ["孙女叫美美，在墨尔本读书"]
    await lin.post(f"/v1/companion/sessions/{sid}/messages", {"text": "你记得我孙女吗"})
    assert brain.ctx["memories"] == ["孙女叫美美，在墨尔本读书"]
    tan = await login("tan")
    assert (await tan.http.delete(f"/v1/companion/memories/{mems[0]['id']}",
                                  headers={"x-kiro-csrf": tan.me["csrf_token"]})).status_code == 404
    assert (await lin.http.delete(f"/v1/companion/memories/{mems[0]['id']}",
                                  headers={"x-kiro-csrf": lin.me["csrf_token"]})).status_code == 200
    assert (await lin.get("/v1/companion/memories")).json() == []


# ---------------------------------------------------------------- nudges & trends


async def test_daily_nudge_in_app_only_once_respects_time_quiet_hours_and_checkin(login):
    lin = await login("lin")
    await _enable(lin, checkin_time="09:30")
    await _fixed_clock(2026, 12, 1, 9, 0)
    assert await C.nudge_tick() == 0  # before the chosen time
    await _fixed_clock(2026, 12, 1, 9, 45)
    assert await C.nudge_tick() == 1
    assert await C.nudge_tick() == 0  # once per day
    home = (await lin.get("/v1/companion")).json()
    assert len(home["nudges"]) == 1 and "Kiro" in home["nudges"][0]["body"]
    # starting a chat answers the nudge
    await lin.post("/v1/companion/sessions", {"mode": "text"})
    assert (await lin.get("/v1/companion")).json()["nudges"] == []
    # quiet hours: no nudge at 22:30 even on a new day
    await _fixed_clock(2026, 12, 2, 22, 30)
    assert await C.nudge_tick() == 0
    # already checked in today: no nudge
    await _fixed_clock(2026, 12, 3, 10, 0)
    async with session_scope() as db:
        p = await db.get(Patient, __import__("uuid").UUID(lin.me["patient_id"]))
        db.add(CheckIn(patient_id=p.id, local_date=datetime(2026, 12, 3).date(), mood=4, highlights=[],
                       status="in_progress", version=1))
    assert await C.nudge_tick() == 0
    # nudges off
    await lin.patch("/v1/companion/profile", {"nudges_enabled": False})
    await _fixed_clock(2026, 12, 4, 10, 0)
    assert await C.nudge_tick() == 0


async def test_trend_rules_raise_one_review_alert_per_day(login):
    import uuid

    lin = await login("lin")
    await _enable(lin)
    await _fixed_clock(2026, 12, 10, 10, 0)
    pid = uuid.UUID(lin.me["patient_id"])
    async with session_scope() as db:
        for i, mood in enumerate([2, 1, 2]):
            db.add(CheckIn(patient_id=pid, local_date=datetime(2026, 12, 10 - i).date(), mood=mood, appetite="poor",
                           highlights=[], status="confirmed", version=1))
        db.add(CheckIn(patient_id=pid, local_date=datetime(2026, 12, 7).date(), appetite="poor", highlights=[],
                       status="confirmed", version=1))
    assert await C.trend_tick() == 2  # low mood + appetite
    assert await C.trend_tick() == 0  # deduplicated per day
    async with session_scope() as db:
        kinds = sorted(a.kind for a in (await db.execute(select(CompanionAlert))).scalars())
    assert kinds == ["appetite_trend", "low_mood_trend"]


# ---------------------------------------------------------------- access control


async def test_companion_access_control(login):
    lin, tan, ben, aisha = await login("lin"), await login("tan"), await login("ben"), await login("aisha")
    await _enable(lin)
    sid = (await lin.post("/v1/companion/sessions", {"mode": "text"})).json()["session"]["id"]
    assert (await tan.get(f"/v1/companion/sessions/{sid}")).status_code == 404
    assert (await tan.post(f"/v1/companion/sessions/{sid}/messages", {"text": "hi"})).status_code == 404
    assert (await ben.get(f"/v1/patients/{lin.me['patient_id']}/wellbeing")).status_code == 404  # not assigned
    assert (await ben.get(f"/v1/companion/sessions/{sid}")).status_code == 404
    assert (await aisha.get(f"/v1/companion/sessions/{sid}")).status_code == 200  # assigned nurse can review
    assert (await aisha.post("/v1/companion/sessions", {"mode": "text"})).status_code == 404  # staff have no companion
    assert (await lin.get(f"/v1/patients/{lin.me['patient_id']}/wellbeing")).status_code == 404


async def test_disabling_companion_ends_active_session_and_forgets_memories(login):
    lin = await login("lin")
    await _enable(lin, memory_enabled=True)
    AC.set_brain_override(ScriptedBrain(BrainResult("好", remember=["喜欢听粤剧"])))
    sid = (await lin.post("/v1/companion/sessions", {"mode": "text"})).json()["session"]["id"]
    await lin.post(f"/v1/companion/sessions/{sid}/messages", {"text": "我喜欢听粤剧"})
    assert len((await lin.get("/v1/companion/memories")).json()) == 1
    await lin.patch("/v1/companion/profile", {"enabled": False, "memory_enabled": False})
    assert (await lin.get(f"/v1/companion/sessions/{sid}")).json()["session"]["status"] == "ended"
    assert (await lin.get("/v1/companion/memories")).json() == []


def test_readback_items_spelled_out_times():
    assert critical_items("Is Thursday at three p.m. okay for you?", "en") == ["Thursday", "three p.m"]


@pytest.mark.parametrize("text,claim", [
    ("我帮您记下了您想把复诊改到星期四下午，诊所会确认能否安排。", True),
    ("I've booked you in for Thursday.", True),
    ("我没办法帮您改预约，您可以问护士。", False),
    ("I can't change appointments myself.", False),
    ("Your nurse can help you reschedule.", False),
])
def test_action_claim_detection(text, claim):
    from kiro_api.ai.safety import action_claim

    assert action_claim(text) is claim


async def test_false_action_claim_is_replaced_and_nurse_alerted(login):
    lin = await login("lin")
    await _enable(lin)
    AC.set_brain_override(ScriptedBrain(BrainResult("我帮您记下了，诊所会确认能否安排星期四。")))
    sid = (await lin.post("/v1/companion/sessions", {"mode": "text"})).json()["session"]["id"]
    r = (await lin.post(f"/v1/companion/sessions/{sid}/messages", {"text": "我想把复诊改到星期四"})).json()
    k = r["kiro_turn"]
    assert k["kind"] == "guarded" and "诊所会确认" not in k["text"] and k["suggest_nurse"]
    async with session_scope() as db:
        a = (await db.execute(select(CompanionAlert))).scalar_one()
    assert a.kind == "asked_for_nurse" and a.severity == "review"


async def test_relay_claim_becomes_true_by_alerting_nurse(login):
    lin = await login("lin")
    await _enable(lin)
    AC.set_brain_override(ScriptedBrain(BrainResult("I'll let your nurse know about your knee.")))
    sid = (await lin.post("/v1/companion/sessions", {"mode": "text"})).json()["session"]["id"]
    r = (await lin.post(f"/v1/companion/sessions/{sid}/messages", {"text": "my knee hurts a bit"})).json()
    assert r["kiro_turn"]["kind"] == "chat" and r["kiro_turn"]["suggest_nurse"]
    async with session_scope() as db:
        assert (await db.execute(select(CompanionAlert))).scalar_one().kind == "asked_for_nurse"
