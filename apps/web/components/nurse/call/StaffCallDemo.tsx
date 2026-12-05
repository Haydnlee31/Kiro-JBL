"use client";
// A scripted staff call for the design page: the real LiveCall with its Brief and Kiro panels, driven by synthetic call
// state, captions and Kiro's work, so the screen can be tried without a patient. Synthetic data only.
import { useEffect, useMemo, useRef, useState } from "react";
import type { Call, CheckIn, CompanionAlert, Insights, PatientContext, Suggestion, TranscriptSegment, Wellbeing } from "@kiro/contracts";
import type { CallMedia } from "@/lib/call";
import { LiveCall } from "../CallPanel";
import type { CallPanelData } from "./useCallPanelData";

type Line = { who: "patient" | "nurse"; zh?: string; en: string; check?: { kind: "number" | "negation"; span: string } };

const SCRIPT: Line[] = [
  { who: "patient", zh: "护士你好，我这两天早上起来有点头晕。", en: "Hello nurse, I've felt a bit dizzy when I get up these two days." },
  { who: "nurse", en: "I'm sorry to hear that. Are you taking your blood pressure tablet as usual?" },
  { who: "patient", zh: "有啊，我每天早上吃三粒。", en: "Yes, I take two tablets every morning.", check: { kind: "number", span: "two tablets" } },
  { who: "nurse", en: "Let me check that. How many tablets do you take each morning?" },
  { who: "patient", zh: "三粒。医生上次说要多吃一粒。", en: "Three. The doctor said last time to take one more." },
  { who: "nurse", en: "Thank you. I'd like the doctor to look at your medicine soon." },
  { who: "patient", zh: "可以下个星期四早上去看医生吗？", en: "Can I see the doctor next Thursday morning?" },
  { who: "nurse", en: "Yes. I'm sending you a time now, please check your phone." },
];

const NURSE = { id: "demo-nurse", display_name: "Nurse Ben", role: "nurse" };
const PATIENT = { id: "demo-patient", display_name: "Mr Tan", role: "patient" };
const CONNECT = 1.2;
const TRANSLATE = 1.0;
const GAP = 2.2;
const isHan = (s: string) => /[一-鿿]/.test(s);
const duration = (t: string) => (isHan(t) ? 0.2 * t.length : 0.3 * t.split(" ").length) + 0.4;

function timeline() {
  let at = 0.8;
  return SCRIPT.map((line) => {
    const said = line.who === "patient" ? line.zh! : line.en;
    const span = { line, said, start: at, end: at + duration(said) };
    at = span.end + (line.who === "patient" ? TRANSLATE : 0) + GAP;
    return span;
  });
}

function envelope(t: number, seed: number) {
  const s = Math.sin(t * 17 + seed) * 0.5 + 0.5;
  const w = Math.sin(t * 5.3 + seed * 2) * 0.5 + 0.5;
  return Math.max(0, Math.sin(t * 23 + seed) ** 2 * (0.45 + 0.55 * s) * (0.5 + 0.5 * w));
}

const iso = (msFromNow: number) => new Date(Date.now() + msFromNow).toISOString();
const dayIso = (days: number, h = 0, m = 0) => {
  const d = new Date();
  d.setDate(d.getDate() + days);
  d.setHours(h, m, 0, 0);
  return d.toISOString();
};
const localDate = (daysAgo: number) => {
  const d = new Date();
  d.setDate(d.getDate() - daysAgo);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};

function demoContext(): PatientContext {
  const fact = (id: string, fact_type: string, title: string, content: string) => ({
    id, fact_key: id, fact_type, title, content, content_patient_language: null, structured: {}, source: "demo",
    provenance: "clinician_recorded" as const, version: 1, effective_date: localDate(30), status: "active" as const, synthetic: true,
  });
  return {
    patient_id: "demo-patient", display_name: "Mr Tan", preferred_language: "zh", timezone: "Asia/Singapore", reminders_opt_out: false,
    facts: [
      fact("f1", "medication_instruction", "Amlodipine 5 mg", "1 tablet every morning, for blood pressure"),
      fact("f2", "allergy", "Allergies", "Penicillin (rash)"),
      fact("f3", "condition", "Follow-up", "Blood pressure review after the dose change on 28 Nov"),
    ],
    appointments: [
      { id: "a1", kind: "diabetes_review", starts_at: dayIso(12, 10, 0), ends_at: dayIso(12, 10, 30), timezone: "Asia/Singapore", clinician: "Dr Lim", location: "Clinic B", status: "scheduled", version: 1, synthetic: true },
    ],
    family_caregivers: [],
    synthetic: true,
  };
}

function demoWellbeing(): Wellbeing {
  const moods = [4, 4, 3, null, 4, 5, 4, 3, 4, null, 2, 3, 2, 2];
  const checkins: CheckIn[] = moods.flatMap((mood, i) =>
    mood == null
      ? []
      : [{ id: `c${i}`, patient_id: "demo-patient", local_date: localDate(13 - i), mood, sleep: mood <= 2 ? "poor" : "ok", appetite: "normal", pain: "none", medication: "taken", highlights: [], status: "confirmed", confirmed_at: iso(-86400_000), version: 1 } as CheckIn],
  );
  const alerts: CompanionAlert[] = [
    { id: "al1", patient_id: "demo-patient", conversation_id: "demo-conv", session_id: null, turn_id: null, kind: "low_mood", severity: "review", source: "trend",
      detail: "Low mood on 3 recent check-ins", status: "open", created_at: iso(-3 * 86400_000), acknowledged_at: null, resolved_at: null, version: 1, quote: "Can't sleep at night, I keep waking up." },
  ];
  return { patient_id: "demo-patient", profile: {} as Wellbeing["profile"], streak_days: 0, checkins, alerts, sessions: [] };
}

function insightsAt(step: number, booked = false): Insights | null {
  if (step < 1) return null;
  const base = { conversation_id: "demo-conv", call_id: "demo-call", source_counts: {}, status: "ready" as const, generator: "demo", updated_at: iso(-4000) };
  if (step < 3) return { ...base, revision: 1, summary: "Mr Tan has felt dizzy on getting up for two days.", key_points: [], follow_ups: [], concerns: [] };
  if (step < 5) return { ...base, revision: 2, summary: "Mr Tan has felt dizzy on getting up for two days. He mentioned his blood-pressure tablets; the count needs confirming.", key_points: [], follow_ups: [], concerns: ["Tablet count unclear in translation"] };
  if (step < 7) return { ...base, revision: 3, summary: "Mr Tan has felt dizzy on getting up for two days. He says he takes 3 amlodipine tablets each morning; the record says 1.", key_points: [], follow_ups: ["Ask the doctor to review the amlodipine dose"], concerns: ["Says 3 amlodipine tablets each morning; record says 1", "Dizziness on standing: ask about falls"] };
  if (booked) return { ...base, revision: 5, summary: "Mr Tan has felt dizzy on getting up for two days and says he takes 3 amlodipine tablets each morning against 1 in the record. He is booked to see Dr Lim on Thursday morning.", key_points: [], follow_ups: ["Ask the doctor to review the amlodipine dose"], concerns: ["Says 3 amlodipine tablets each morning; record says 1", "Dizziness on standing: ask about falls"] };
  return { ...base, revision: 4, summary: "Mr Tan has felt dizzy on getting up for two days and says he takes 3 amlodipine tablets each morning against 1 in the record. He asked to see the doctor next Thursday morning.", key_points: [], follow_ups: ["Ask the doctor to review the amlodipine dose", "Offer a Thursday morning appointment"], concerns: ["Says 3 amlodipine tablets each morning; record says 1", "Dizziness on standing: ask about falls"] };
}

function demoSuggestion(status: Suggestion["status"]): Suggestion {
  return {
    id: "sug1", conversation_id: "demo-conv", kind: "appointment", status, revision: 1, tool: "book", appointment_id: null, appointment_kind: "general",
    appointment_version: null, slot_id: "slot1", starts_at: dayIso(7, 9, 30), ends_at: dayIso(7, 10, 0), timezone: "Asia/Singapore", clinician: "Dr Lim",
    location: "Clinic B", previous_starts_at: null, preference: {} as Suggestion["preference"], matches_preference: true,
    rationale: "Mr Tan asked to see the doctor next Thursday morning.", trigger_quote: "可以下个星期四早上去看医生吗？", trigger_source: "call", requested_by: "patient",
    evidence: [], newer_request: null, offer_text: null, offer_text_en: null, reminder_plan: [], failure_reason: null, supersedes_id: null, action_id: null,
    offer_message_id: null, sent_by: null, sent_at: null, responded_at: null, closed_at: null, generator: "demo", created_at: iso(0), updated_at: iso(0), alternatives: [],
  };
}

export function StaffCallDemo() {
  const [run, setRun] = useState(0);
  return <DemoCall key={run} onRestart={() => setRun((n) => n + 1)} />;
}

function DemoCall({ onRestart }: { onRestart: () => void }) {
  const [clock, setClock] = useState(0);
  const [consent, setConsent] = useState(true);
  const [listen, setListen] = useState(false);
  const [volume, setVolume] = useState(0.2);
  const [muted, setMuted] = useState(false);
  const [offer, setOffer] = useState<null | "pending" | "offered" | "booked" | "dismissed">(null);
  const started = useRef(new Date().toISOString());
  const activeAt = useRef<string | null>(null);
  const spans = useMemo(timeline, []);
  // ?t=SECONDS jumps ahead (used for screenshots).
  const skip = useRef(typeof window !== "undefined" ? Number(new URLSearchParams(window.location.search).get("t") ?? 0) : 0);

  useEffect(() => {
    let raf = 0;
    let last = performance.now();
    let t = skip.current;
    const loop = (now: number) => {
      raf = requestAnimationFrame(loop);
      t += Math.min(0.1, (now - last) / 1000);
      last = now;
      setClock(Math.round(t * 20) / 20);
    };
    raf = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(raf);
  }, []);

  const callT = clock - CONNECT;
  const active = callT > 0;
  if (active && !activeAt.current) activeAt.current = new Date(Date.now() - callT * 1000).toISOString();
  const step = spans.filter((sp) => callT >= sp.end + (sp.line.who === "patient" ? TRANSLATE : 0)).length;

  useEffect(() => {
    if (step >= 7 && offer === null) setOffer("pending");
  }, [step, offer]);
  useEffect(() => {
    if (offer !== "offered") return;
    const t = setTimeout(() => setOffer("booked"), 4000);
    return () => clearTimeout(t);
  }, [offer]);

  const segments: TranscriptSegment[] = [];
  if (active) {
    spans.forEach((sp, i) => {
      if (callT < sp.start) return;
      const nurse = sp.line.who === "nurse";
      const p = Math.min(1, (callT - sp.start) / (sp.end - sp.start));
      const han = isHan(sp.said);
      const parts = han ? [...sp.said] : sp.said.split(" ");
      const partial = p < 1;
      const text = partial ? parts.slice(0, Math.ceil(p * parts.length)).join(han ? "" : " ") : sp.said;
      const ready = callT >= sp.end + TRANSLATE;
      const chk = sp.line.check;
      segments.push({
        id: `seg-${i}`, call_id: "demo-call", speaker_role: nurse ? "nurse" : "patient", speaker: nurse ? NURSE : PATIENT,
        utterance_seq: i, revision: partial ? 0 : 1, state: partial ? "partial" : "final", text, machine_text: text,
        language: nurse ? "en" : "zh", timing_kind: "segment", started_at: started.current, ended_at: partial ? null : started.current,
        provider: "demo", provider_confidence: null, uncertainty_reasons: [], flagged: false, correction_reason: null,
        translation: !nurse && !partial
          ? { target_language: "en", text: ready ? sp.line.en : null, status: ready ? "ready" : "pending", provider: "demo", source_revision: 1,
              clarification_needed: !!chk, uncertain_spans: chk ? [`check:${chk.kind}_mismatch`, chk.span] : [], critical_entities: [] }
          : null,
        shown_to_listener_at: null,
      });
    });
  }

  const speakingNow = spans.find((sp) => callT >= sp.start && callT < sp.end);
  const reading = listen ? spans.find((sp) => sp.line.who === "patient" && callT >= sp.end + TRANSLATE && callT < sp.end + TRANSLATE + 2.4) : undefined;
  const live = useRef({ speakingNow, reading, muted, volume });
  live.current = { speakingNow, reading, muted, volume };

  const call: Call = {
    id: "demo-call", conversation_id: "demo-conv", caller: PATIENT, callee: NURSE, status: active ? "active" : "accepted", end_reason: null, version: 1,
    patient_language: "zh", staff_language: "en", patient_consent: true, staff_consent: consent, caller_in_room: true, callee_in_room: true, assist_status: "on",
    created_at: started.current, accepted_at: started.current, active_at: active ? activeAt.current : null, ended_at: null, ring_timeout_s: 45,
    interpreter_listeners: listen ? [NURSE.id] : [], interpreter_active_for: listen && consent ? [NURSE.id] : [],
  };

  const media: CallMedia = {
    mediaState: active ? "connected" : "connecting", muted, micError: null, mediaError: null, remoteNames: [PATIENT.display_name],
    toggleMute: () => setMuted((m) => !m), unlockAudio: () => {}, commitTurn: () => {}, leave: () => {},
    voiceLevels: {
      other: () => (live.current.speakingNow?.line.who === "patient" ? envelope(performance.now() / 1000, 1) * (live.current.reading ? live.current.volume * 2 : 1) : 0),
      mine: () => (live.current.speakingNow?.line.who === "nurse" && !live.current.muted ? envelope(performance.now() / 1000, 4) * 0.8 : 0),
    },
    interpreter: {
      available: active, enabled: listen, active: listen && consent && active, waitingForCaptions: listen && !consent, connected: listen,
      speaking: !!reading, level: () => (live.current.reading ? envelope(performance.now() / 1000, 7) : 0), originalVolume: volume, busy: false, error: null,
      setEnabled: async (on) => setListen(on), setOriginalVolume: setVolume,
    },
  };

  const ctx = useMemo(demoContext, []);
  const wellbeing = useMemo(demoWellbeing, []);
  const sug = offer && offer !== "dismissed" ? demoSuggestion(offer) : null;
  const panelData: CallPanelData = {
    patientName: "Mr Tan",
    ctx: clock > 0.6 ? ctx : null,
    wellbeing: clock > 0.9 ? wellbeing : null,
    reason: { text: "I feel dizzy every morning, can the nurse call me?", original: "我每天早上都头晕，护士可以打给我吗？", originalLanguage: "zh", at: iso(-40 * 60_000), source: "message" },
    insights: insightsAt(step, offer === "booked"),
    suggestions: sug ? [sug] : [],
    onSuggestion: () => {},
    sendSuggestion: async (x) => {
      await new Promise((r) => setTimeout(r, 500));
      setOffer("offered");
      return { ...x, status: "offered" };
    },
    dismissSuggestion: async (x) => {
      setOffer("dismissed");
      return { ...x, status: "dismissed" };
    },
  };

  return (
    <LiveCall
      call={call}
      myId={NURSE.id}
      media={media}
      segments={segments}
      busy={false}
      panelData={panelData}
      onEnd={onRestart}
      onCancel={onRestart}
      onCallUpdate={() => {}}
      onConsent={async (v) => {
        setConsent(v);
        return { ...call, staff_consent: v };
      }}
    />
  );
}
