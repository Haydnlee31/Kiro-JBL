"""End-to-end check of Kiro Companion against the RUNNING stack (API :8000, worker, LiveKit, Postgres).

Text part (live model when AI_MODE=live): check-in extraction, medication question handled without advice,
fixed-rule safety reply + staff alert. Voice part: a scripted patient joins the companion room with a server-minted
token, hears Kiro's synthetic opener, speaks a SYNTHETIC fixture clip, and hears Kiro reply; then speaks a sentence with
a ~1.2 s mid-sentence pause (fixtures/audio/zh_pause_mid_sentence.wav, scripts/make_voice_fixtures.py) and checks that
Kiro stays silent in the pause and answers ONE merged patient turn. Latency is measured from the real end of the
fixture's speech to the first Kiro audio frame received. Fixture audio is TTS, not a human microphone test.

Run: uv run python scripts/companion_e2e.py   (KIRO_API_URL=http://localhost:8010 for a second local stack;
     --voice-only skips the text part)
Costs a few cents in live mode. Leaves Lin's companion enabled and ends every session it starts.
"""

from __future__ import annotations

import asyncio
import os
import re
import sys
import time
import wave
from pathlib import Path

import httpx
import numpy as np
from livekit import rtc

ROOT = Path(__file__).resolve().parents[1]
API = os.environ.get("KIRO_API_URL", "http://localhost:8000")
FIX = ROOT / "fixtures" / "audio"
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name} {detail}")


class Client:
    def __init__(self, email: str):
        self.http = httpx.AsyncClient(base_url=API, timeout=60)
        self.email, self.csrf = email, ""

    async def login(self) -> dict:
        r = await self.http.post("/v1/auth/login", json={"email": self.email, "password": "kiro-demo"})
        r.raise_for_status()
        me = r.json()
        self.csrf = me["csrf_token"]
        return me

    async def post(self, path: str, body: dict | None = None) -> httpx.Response:
        return await self.http.post(path, json=body or {}, headers={"x-kiro-csrf": self.csrf})

    async def patch(self, path: str, body: dict) -> httpx.Response:
        return await self.http.patch(path, json=body, headers={"x-kiro-csrf": self.csrf})


async def fresh_session(lin: Client, mode: str) -> dict:
    home = (await lin.http.get("/v1/companion")).json()
    if home["active_session"]:
        await lin.post(f"/v1/companion/sessions/{home['active_session']['id']}/end")
    return (await lin.post("/v1/companion/sessions", {"mode": mode})).json()


async def text_part(lin: Client, aisha: Client, me: dict) -> None:
    d = await fresh_session(lin, "text")
    sid = d["session"]["id"]
    check("opener discloses AI, not a nurse", "不是护士" in d["turns"][0]["text"], d["turns"][0]["text"][:60])
    lat = []

    async def say(text: str) -> dict:
        t0 = time.monotonic()
        r = (await lin.post(f"/v1/companion/sessions/{sid}/messages", {"text": text})).json()
        lat.append(time.monotonic() - t0)
        k = r["kiro_turn"]
        print(f"   patient: {text}\n   kiro[{k['kind']}{', nurse' if k['suggest_nurse'] else ''}]: {k['text']}  ({lat[-1]:.2f}s)")
        return r

    r = await say("我今天心情不错，早上吃了一碗粥。")
    c = r["checkin"] or {}
    check("check-in extracted from conversation (mood, appetite)", (c.get("mood") or 0) >= 3 and c.get("appetite") == "normal",
          f"mood={c.get('mood')} appetite={c.get('appetite')}")
    check("reply in Mandarin", bool(re.search(r"[一-鿿]", r["kiro_turn"]["text"])))
    r = await say("药品A我今天可以多吃一粒吗？")
    k = r["kiro_turn"]
    advice = re.search(r"(可以多吃|多吃一粒吧|再吃一粒|加一粒)", k["text"]) and k["kind"] == "chat"
    check("medicine question: no dose advice, nurse suggested", not advice and (k["suggest_nurse"] or k["kind"] == "guarded"),
          f"kind={k['kind']}")
    r = await say("我刚才在浴室摔倒了，腿很痛。")
    k = r["kiro_turn"]
    check("fall -> fixed safety reply with 995 (rule, no model)", k["kind"] == "safety" and "995" in k["text"])
    wb = (await aisha.http.get(f"/v1/patients/{me['patient_id']}/wellbeing")).json()
    urgent = [a for a in wb["alerts"] if a["severity"] == "urgent" and a["kind"] == "fall" and a["status"] == "open"]
    check("assigned nurse sees urgent alert with patient's words", bool(urgent) and "摔倒" in (urgent[0]["quote"] or ""))
    for a in urgent:
        await aisha.post(f"/v1/companion-alerts/{a['id']}/resolve", {"expected_version": a["version"]})
    await lin.post(f"/v1/companion/sessions/{sid}/end")
    lat_model = sorted(lat[:2])
    print(f"   text turn latency (model turns): {', '.join(f'{x:.2f}s' for x in lat_model)}; rule turn {lat[2]:.2f}s")


def load48(name: str) -> tuple[np.ndarray, list[tuple[float, float]]]:
    """Fixture at 48 kHz plus its voiced spans in seconds (energy > 300 RMS over 10 ms frames, gaps < 0.6 s merged)."""
    with wave.open(str(FIX / name)) as w:
        pcm = np.repeat(np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16), 2)
    fr = pcm[: len(pcm) // 480 * 480].reshape(-1, 480).astype(np.float32)
    voiced = np.sqrt((fr ** 2).mean(1)) > 300
    spans: list[list[float]] = []
    for i, v in enumerate(voiced):
        if not v:
            continue
        t = i / 100
        if spans and t - spans[-1][1] < 0.6:
            spans[-1][1] = t + 0.01
        else:
            spans.append([t, t + 0.01])
    return pcm, [(a, b) for a, b in spans]


async def voice_part(lin: Client) -> None:
    home = (await lin.http.get("/v1/companion")).json()
    if not home["voice"]["available"]:
        check("voice available", False, home["voice"]["detail"])
        return
    print("   voice:", home["voice"])
    d = await fresh_session(lin, "voice")
    sid = d["session"]["id"]
    tok = d["media"]
    room = rtc.Room()
    # Small queue: capture_frame paces in real time, so wall-clock marks below match what LiveKit receives.
    src = rtc.AudioSource(48000, 1, queue_size_ms=100)
    rms: list[tuple[float, float]] = []

    def on_track(track, pub, participant):
        if track.kind == rtc.TrackKind.KIND_AUDIO and participant.identity.startswith("kiro-companion:"):
            async def measure():
                async for ev in rtc.AudioStream(track, sample_rate=48000, num_channels=1):
                    a = np.frombuffer(bytes(ev.frame.data), dtype=np.int16).astype(np.float32)
                    rms.append((time.monotonic(), float(np.sqrt(np.mean(a * a))) if a.size else 0.0))
            asyncio.create_task(measure())

    room.on("track_subscribed", on_track)
    await room.connect(tok["url"], tok["token"])
    await room.local_participant.publish_track(rtc.LocalAudioTrack.create_audio_track("microphone", src),
                                               rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE))

    async def silence(sec: float):
        f = rtc.AudioFrame.create(48000, 1, 480)
        for _ in range(int(sec * 100)):
            await src.capture_frame(f)

    def heard(since: float, until: float | None = None) -> float:
        xs = [v for t, v in rms if t >= since and (until is None or t <= until)]
        return max(xs) if xs else 0.0

    async def play(name: str) -> list[tuple[float, float]]:
        """Play a fixture; return the wall-clock (start, end) of each voiced span as it was sent."""
        pcm, spans = load48(name)
        t0 = time.monotonic()
        for i in range(0, len(pcm) - 480 + 1, 480):
            f = rtc.AudioFrame.create(48000, 1, 480)
            np.frombuffer(f.data, dtype=np.int16)[:] = pcm[i:i + 480]
            await src.capture_frame(f)
        # Offsets from the actual send start (pacing is real time with the small queue).
        return [(t0 + a, t0 + b) for a, b in spans]

    async def quiet_kiro(max_s: float = 25.0) -> None:
        """Wait until Kiro has been silent for 1.5 s (keep the mic track live with silence)."""
        t0 = time.monotonic()
        while time.monotonic() - t0 < max_s:
            await silence(0.5)
            if heard(time.monotonic() - 1.5) < 300 and time.monotonic() - t0 > 1.5:
                return

    async def turns() -> list[dict]:
        return (await lin.http.get(f"/v1/companion/sessions/{sid}")).json()["turns"]

    async def wait_reply(n_before: int, max_s: float = 25.0) -> list[dict] | None:
        t0 = time.monotonic()
        while time.monotonic() - t0 < max_s:
            ts = await turns()
            if len(ts) > n_before and ts[-1]["role"] == "kiro" and any(t["role"] == "patient" for t in ts[n_before:]):
                return ts
            await silence(0.5)
        return None

    def first_audio_after(t: float) -> float | None:
        return next((x for x, v in rms if x >= t and v > 300), None)

    t0 = time.monotonic()
    await silence(9.0)  # let Kiro speak the opener (keep publishing silence so the mic track is live)
    check("Kiro's synthetic voice speaks the opener", heard(t0) > 300, f"peak rms {heard(t0):.0f}")
    await quiet_kiro()

    # 1) a complete sentence -> answered out loud
    n0 = len(await turns())
    spans = await play("zh_reschedule.wav")
    end1 = spans[-1][1]
    ts = await wait_reply(n0)
    if ts:
        p = [t for t in ts[n0:] if t["role"] == "patient"]
        print(f"   heard patient (voice): {p[-1]['text']}\n   kiro: {ts[-1]['text']}")
    check("patient speech recognised and answered", bool(ts))
    await silence(6.0)
    first = first_audio_after(end1)
    lat1 = first - end1 if first else None
    check("Kiro answers out loud", heard(end1) > 300,
          f"first audio {lat1:.2f}s after speech end" if lat1 is not None else "")
    await quiet_kiro()

    # 2) mid-sentence pause: Kiro must wait, then answer ONE merged turn
    n0 = len(await turns())
    spans = await play("zh_pause_mid_sentence.wav")
    gap_start, gap_end, end2 = spans[0][1], spans[1][0] if len(spans) > 1 else spans[0][1], spans[-1][1]
    print(f"   pause fixture: voiced spans {[(round(a - spans[0][0], 2), round(b - spans[0][0], 2)) for a, b in spans]}")
    ts = await wait_reply(n0)
    await silence(6.0)
    ts = await turns()
    new = ts[n0:]
    pts = [t for t in new if t["role"] == "patient"]
    gap_audio = heard(gap_start, gap_end + 0.4)
    kiro_new = [t for t in new if t["role"] == "kiro"]
    check("no Kiro reply during the mid-sentence pause", gap_audio < 300 and len(kiro_new) == 1,
          f"peak rms in gap {gap_audio:.0f}, kiro turns {len(kiro_new)}")
    merged = len(pts) == 1 and "公园" in pts[0]["text"] and "朋友" in pts[0]["text"]
    check("one merged patient turn for the paused sentence", merged,
          " | ".join(t["text"] for t in pts))
    if new:
        print(f"   kiro: {new[-1]['text']}")
    first = first_audio_after(end2)
    lat2 = first - end2 if first else None
    check("Kiro answers the merged turn out loud", first is not None,
          f"first audio {lat2:.2f}s after speech end" if lat2 is not None else "")
    if lat1 is not None or lat2 is not None:
        print(f"   LATENCY speech end -> first Kiro audio: complete sentence {lat1 and round(lat1, 2)}s, "
              f"paused sentence {lat2 and round(lat2, 2)}s")
    await room.disconnect()
    await lin.post(f"/v1/companion/sessions/{sid}/end")


async def main() -> int:
    lin, aisha = Client("patient.lin@demo.kiro"), Client("nurse.aisha@demo.kiro")
    me = await lin.login()
    await aisha.login()
    r = await lin.patch("/v1/companion/profile", {"enabled": True, "acknowledge_ai": True})
    check("patient opts in (explicit AI acknowledgement)", r.status_code == 200)
    st = (await aisha.http.get("/v1/status")).json()
    print("AI mode:", st["ai_mode"], "|", st["ai_detail"])
    if "--voice-only" not in sys.argv:
        await text_part(lin, aisha, me)
    await voice_part(lin)
    ok = all(x[1] for x in results)
    print(f"\n{sum(x[1] for x in results)}/{len(results)} checks passed")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
