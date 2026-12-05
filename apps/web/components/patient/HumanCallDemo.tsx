"use client";
// A scripted call with a nurse, for the design page: the real CallScreen driven by synthetic call state, captions,
// voices and interpreter, so the call screen can be tried without a second person. Synthetic data only.
import { useEffect, useMemo, useRef, useState } from "react";
import type { Call, TranscriptSegment } from "@kiro/contracts";
import type { CallMedia } from "@/lib/call";
import { SegmentedControl } from "../ui";
import { CallScreen } from "./CallScreen";

type Line = { who: "nurse" | "me"; en: string; zh: string };

const SCRIPT: Line[] = [
  { who: "nurse", en: "Hello Mdm Lin, this is Nurse Aisha from the clinic.", zh: "林女士您好，我是诊所的护士 Aisha。" },
  { who: "nurse", en: "How have you been feeling since your last visit?", zh: "上次看诊以后，您感觉怎么样？" },
  { who: "me", zh: "还可以，就是晚上睡得不太好。", en: "Not bad, but I don't sleep well at night." },
  { who: "nurse", en: "I'm sorry to hear that. Are you still taking Demo Medicine A after dinner?", zh: "听到这个很抱歉。您还在晚饭后吃 Demo Medicine A 吗？" },
  { who: "me", zh: "是的，每天都吃。", en: "Yes, every day." },
  { who: "nurse", en: "Good. I'll ask the doctor about your sleep and call you back tomorrow morning.", zh: "好的。我会请医生看看您的睡眠问题，明天早上给您回电话。" },
];

const RING = 3.2;
const CONNECT = 1.2;
const TRANSLATE = 0.8;
const GAP = 1.4;
const NURSE = { id: "demo-nurse", display_name: "Nurse Aisha", role: "nurse" };
const ME = { id: "demo-patient", display_name: "Lin Mei", role: "patient" };

const isHan = (s: string) => /[一-鿿]/.test(s);
const speechFor = (l: Line, zhPatient: boolean) => (l.who === "nurse" ? l.en : zhPatient ? l.zh : l.en);
const duration = (text: string) => (isHan(text) ? 0.22 * text.length : 0.34 * text.split(" ").length) + 0.4;

/** When each line starts and stops being spoken, on the call clock (seconds since the call went active). */
function timeline(zhPatient: boolean) {
  let at = 0.8;
  return SCRIPT.map((l) => {
    const said = speechFor(l, zhPatient);
    const span = { line: l, said, start: at, end: at + duration(said) };
    at = span.end + (l.who === "nurse" && zhPatient ? TRANSLATE : 0) + GAP;
    return span;
  });
}

function envelope(t: number, seed: number) {
  // Syllable-shaped bumps, deterministic in time.
  const s = Math.sin(t * 17 + seed) * 0.5 + 0.5;
  const w = Math.sin(t * 5.3 + seed * 2) * 0.5 + 0.5;
  return Math.max(0, Math.sin(t * 23 + seed) ** 2 * (0.45 + 0.55 * s) * (0.5 + 0.5 * w));
}

export function HumanCallDemo() {
  const [run, setRun] = useState(0);
  const [zhPatient, setZhPatient] = useState(true);
  const [zhApp, setZhApp] = useState(false);
  return (
    <div className="flex flex-col items-center gap-4 lg:flex-row lg:items-start lg:justify-center lg:gap-10">
      <div
        className="relative h-[min(780px,calc(100svh-120px))] min-h-[620px] w-[min(100%,390px)] overflow-hidden rounded-[44px] border-[8px] border-[#221c2a] shadow-[0_30px_80px_rgb(0_0_0/.45)]"
        // A transform makes this frame the containing block for the call screen's fixed layout.
        style={{ transform: "translateZ(0)" }}
      >
        <DemoCall key={`${run}:${zhPatient}`} callId={`demo-call-${run}-${zhPatient ? "zh" : "en"}`} zhPatient={zhPatient} zhApp={zhApp} onRestart={() => setRun((n) => n + 1)} />
      </div>
      <div className="flex w-full max-w-sm flex-col gap-3 text-sm text-ink-2">
        <p>
          A scripted call with Nurse Aisha plays on its own. Try Listen to Kiro, tap a translated line to see the original,
          use the quick asks, or turn captions off.
        </p>
        <label className="flex flex-col gap-1">
          <span className="text-caption text-muted">Patient speaks</span>
          <SegmentedControl aria-label="Patient speaks" size="sm" value={zhPatient ? "zh" : "en"} onChange={(v) => setZhPatient(v === "zh")}
            options={[{ value: "zh", label: "Mandarin" }, { value: "en", label: "English" }]} />
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-caption text-muted">App language</span>
          <SegmentedControl aria-label="App language" size="sm" value={zhApp ? "zh" : "en"} onChange={(v) => setZhApp(v === "zh")}
            options={[{ value: "en", label: "English" }, { value: "zh", label: "中文" }]} />
        </label>
        <div className="flex gap-2">
          <button type="button" className="rounded-full bg-sunken px-3 py-1.5 font-medium text-ink hover:bg-raised" onClick={() => setRun((n) => n + 1)} data-testid="demo-restart">
            Restart call
          </button>
          <button type="button" className="rounded-full bg-sunken px-3 py-1.5 font-medium text-ink hover:bg-raised" onClick={() => window.dispatchEvent(new Event("kiro-demo-drop"))} data-testid="demo-drop">
            Drop the line
          </button>
        </div>
      </div>
    </div>
  );
}

function DemoCall({ callId, zhPatient, zhApp, onRestart }: { callId: string; zhPatient: boolean; zhApp: boolean; onRestart: () => void }) {
  const [clock, setClock] = useState(0); // seconds since the demo started, paused while the line is down
  const [consent, setConsent] = useState<{ patient: boolean | null; staff: boolean | null }>({ patient: null, staff: null });
  const [listen, setListen] = useState<{ on: boolean; since: number }>({ on: false, since: 0 });
  const [volume, setVolume] = useState(0.2);
  const [muted, setMuted] = useState(false);
  const [status, setStatus] = useState<Call["status"]>("ringing");
  const [drop, setDrop] = useState<{ until: number; gaps: number[] }>({ until: 0, gaps: [] });
  const [ended, setEnded] = useState(false);
  const [offAt, setOffAt] = useState<number | null>(null); // call clock when captions were turned off
  const live = useRef({ clock: 0, wall: 0 });
  const startedAt = useRef<string | null>(null);

  useEffect(() => {
    let raf = 0;
    let last = performance.now();
    const loop = (now: number) => {
      raf = requestAnimationFrame(loop);
      const dt = Math.min(0.1, (now - last) / 1000);
      last = now;
      live.current.wall += dt;
      if (live.current.wall < drop.until || ended) return;
      live.current.clock += dt;
      setClock(Math.round(live.current.clock * 20) / 20);
    };
    raf = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(raf);
  }, [drop.until, ended]);

  useEffect(() => {
    const onDrop = () => {
      if (status !== "active") return;
      setDrop((d) => ({ until: live.current.wall + 2.6, gaps: [...d.gaps, live.current.clock] }));
    };
    window.addEventListener("kiro-demo-drop", onDrop);
    return () => window.removeEventListener("kiro-demo-drop", onDrop);
  }, [status]);

  const dropping = live.current.wall < drop.until;
  const callT = clock - RING - CONNECT; // seconds since active
  useEffect(() => {
    if (ended) return;
    const next = clock < RING ? "ringing" : clock < RING + CONNECT ? "accepted" : "active";
    if (next !== status) setStatus(next);
  }, [clock, status, ended]);
  // The nurse's screen turns captions on by default too.
  useEffect(() => {
    if (status !== "ringing" && consent.staff === null) {
      const t = setTimeout(() => setConsent((c) => ({ ...c, staff: true })), 500);
      return () => clearTimeout(t);
    }
  }, [status, consent.staff]);

  const spans = useMemo(() => timeline(zhPatient), [zhPatient]);
  const lang = zhPatient ? "zh" : "en";
  const captionsOn = !!consent.patient && !!consent.staff;
  if (status === "active" && !startedAt.current) startedAt.current = new Date().toISOString();
  const started = startedAt.current ?? new Date().toISOString();

  const segments: TranscriptSegment[] = [];
  if (status === "active" && callT > 0) {
    const gaps = [...drop.gaps].map((g) => g - RING - CONNECT);
    let g = 0;
    spans.forEach((sp, i) => {
      while (g < gaps.length && gaps[g] <= sp.start) segments.push(gapSegment(`gap-${g}`, gaps[g++]));
      // Lines said while captions were off are never captioned; earlier ones stay on screen.
      if (callT < sp.start || (!captionsOn && (offAt == null || sp.start >= offAt))) return;
      const nurse = sp.line.who === "nurse";
      const p = Math.min(1, (callT - sp.start) / (sp.end - sp.start));
      const parts = isHan(sp.said) ? [...sp.said] : sp.said.split(" ");
      const partial = p < 1;
      const text = partial ? parts.slice(0, Math.ceil(p * parts.length)).join(isHan(sp.said) ? "" : " ") : sp.said;
      const translates = nurse && zhPatient;
      const ready = callT >= sp.end + TRANSLATE;
      segments.push({
        id: `seg-${i}`,
        call_id: "demo-call",
        speaker_role: nurse ? "nurse" : "patient",
        speaker: nurse ? NURSE : ME,
        utterance_seq: i,
        revision: partial ? 0 : 1,
        state: partial ? "partial" : "final",
        text,
        machine_text: text,
        language: nurse ? "en" : lang,
        timing_kind: "segment",
        started_at: started,
        ended_at: partial ? null : started,
        provider: "demo",
        provider_confidence: null,
        uncertainty_reasons: [],
        flagged: false,
        correction_reason: null,
        translation: translates && !partial
          ? { target_language: "zh", text: ready ? sp.line.zh : null, status: ready ? "ready" : "pending", provider: "demo", source_revision: 1, clarification_needed: false, uncertain_spans: [], critical_entities: [] }
          : null,
        shown_to_listener_at: null,
      });
    });
    while (g < gaps.length && gaps[g] <= callT) segments.push(gapSegment(`gap-${g}`, gaps[g++]));
  }

  // Kiro reads each translated line that becomes ready while Listen is on.
  const readingSpan = zhPatient && listen.on && captionsOn
    ? spans.find((sp) => sp.line.who === "nurse" && callT >= sp.end + TRANSLATE && callT < sp.end + TRANSLATE + 0.2 * sp.line.zh.length && sp.end + TRANSLATE >= listen.since)
    : undefined;
  const speakingNow = spans.find((sp) => callT >= sp.start && callT < sp.end);
  const state = useRef({ callT, speakingNow, readingSpan, muted, volume });
  state.current = { callT, speakingNow, readingSpan, muted, volume };

  const myId = ME.id;
  const call: Call = {
    id: callId,
    conversation_id: "demo-conv",
    caller: ME,
    callee: NURSE,
    status: ended ? "ended" : status === "active" && dropping ? "reconnecting" : status,
    end_reason: ended ? "ended_by_patient" : null,
    version: 1,
    patient_language: lang,
    staff_language: "en",
    patient_consent: consent.patient,
    staff_consent: consent.staff,
    caller_in_room: true,
    callee_in_room: status !== "ringing",
    assist_status: "on",
    created_at: started,
    accepted_at: status === "ringing" ? null : started,
    active_at: status === "active" ? started : null,
    ended_at: null,
    ring_timeout_s: 45,
    interpreter_listeners: listen.on ? [myId] : [],
    interpreter_active_for: listen.on && captionsOn ? [myId] : [],
  };

  const media: CallMedia = {
    mediaState: status === "ringing" ? "connecting" : dropping ? "reconnecting" : "connected",
    muted,
    micError: null,
    mediaError: null,
    remoteNames: [NURSE.display_name],
    toggleMute: () => setMuted((m) => !m),
    unlockAudio: () => {},
    commitTurn: () => {},
    leave: () => {},
    voiceLevels: {
      other: () => {
        const s = state.current;
        if (s.speakingNow?.line.who !== "nurse") return 0;
        return envelope(performance.now() / 1000, 1) * (s.readingSpan ? s.volume * 2 : 1);
      },
      mine: () => {
        const s = state.current;
        return s.speakingNow?.line.who === "me" && !s.muted ? envelope(performance.now() / 1000, 4) * 0.8 : 0;
      },
    },
    interpreter: {
      available: status !== "ringing" && (captionsOn || listen.on),
      enabled: listen.on,
      active: listen.on && captionsOn && status === "active",
      waitingForCaptions: listen.on && !captionsOn,
      connected: listen.on,
      speaking: !!readingSpan,
      level: () => (state.current.readingSpan ? envelope(performance.now() / 1000, 7) : 0),
      originalVolume: volume,
      busy: false,
      error: null,
      setEnabled: async (on) => setListen({ on, since: state.current.callT }),
      setOriginalVolume: setVolume,
    },
  };

  return (
    <CallScreen
      call={call}
      myId={myId}
      zh={zhApp}
      lang={lang}
      clinicName="Kiro Clinic"
      media={media}
      segments={segments}
      incomingCue={null}
      captionsAllowed
      callbackState="idle"
      busy={false}
      onCancel={onRestart}
      onEnd={() => setEnded(true)}
      onAccept={() => {}}
      onDecline={() => {}}
      onClose={onRestart}
      onLeaveMessage={onRestart}
      onRequestCallback={() => {}}
      onConsent={async (v) => {
        setOffAt(v ? null : callT);
        setConsent((c) => ({ ...c, patient: v }));
      }}
      sendCue={async () => ({ ok: true })}
    />
  );
}

function gapSegment(id: string, at: number): TranscriptSegment {
  const when = new Date(Date.now() - at * 1000).toISOString();
  return {
    id, call_id: "demo-call", speaker_role: "system", speaker: null, utterance_seq: -1, revision: 0, state: "gap", text: "",
    machine_text: null, language: "en", timing_kind: "segment", started_at: when, ended_at: when, provider: "demo",
    provider_confidence: null, uncertainty_reasons: [], flagged: false, correction_reason: null, translation: null, shown_to_listener_at: null,
  };
}
