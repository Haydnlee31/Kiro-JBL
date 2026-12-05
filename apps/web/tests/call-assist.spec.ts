import { expect, test } from "@playwright/test";
import type { TranscriptSegment } from "@kiro/contracts";
import { NUDGE_DELAY_MS, hasTranslatedLine, initialNudge, nudgeReducer, shouldAutoConsent, type NudgeEvent } from "../lib/callAssist";

const call = (status: string, patient_consent: boolean | null = null, staff_consent: boolean | null = null) =>
  ({ id: "c1", status, patient_consent, staff_consent }) as Parameters<typeof shouldAutoConsent>[0];

test("captions default on once per call, only for my own side, never over a choice already made", () => {
  const none = new Set<string>();
  expect(shouldAutoConsent(call("ringing"), "patient", true, none)).toBe(false);
  for (const status of ["accepted", "active", "reconnecting"]) expect(shouldAutoConsent(call(status), "patient", true, none)).toBe(true);
  for (const status of ["ended", "declined", "missed", "cancelled", "failed"]) expect(shouldAutoConsent(call(status), "patient", true, none)).toBe(false);
  // Turned off (false) or already on (true): leave it alone.
  expect(shouldAutoConsent(call("active", false), "patient", true, none)).toBe(false);
  expect(shouldAutoConsent(call("active", true), "patient", true, none)).toBe(false);
  // The other side's choice does not matter; mine is what is recorded.
  expect(shouldAutoConsent(call("active", false, null), "staff", true, none)).toBe(true);
  expect(shouldAutoConsent(call("active", null, false), "staff", true, none)).toBe(false);
  // Unavailable language: no default (the server would refuse it anyway).
  expect(shouldAutoConsent(call("active"), "patient", false, none)).toBe(false);
  // Tried once already for this call and side: no retry loop.
  expect(shouldAutoConsent(call("active"), "patient", true, new Set(["c1:patient"]))).toBe(false);
  expect(shouldAutoConsent(call("active"), "staff", true, new Set(["c1:patient"]))).toBe(true);
});

const seg = (over: Partial<TranscriptSegment>): TranscriptSegment =>
  ({
    id: "s", call_id: "c1", speaker_role: "nurse", speaker: { id: "nurse", display_name: "Nurse", role: "nurse" }, utterance_seq: 1,
    revision: 1, state: "final", text: "Hello", machine_text: null, language: "en", timing_kind: "segment", started_at: "", ended_at: null,
    provider: "x", provider_confidence: null, uncertainty_reasons: [], flagged: false, correction_reason: null, translation: null,
    shown_to_listener_at: null, ...over,
  }) as TranscriptSegment;
const tr = (text: string | null, status: "ready" | "pending" = "ready", target_language = "zh") =>
  ({ target_language, text, status, provider: "x", source_revision: 1, clarification_needed: false, uncertain_spans: [], critical_entities: [] });

test("the Listen offer waits for a sentence translated from the other person", () => {
  expect(hasTranslatedLine([seg({})], "me", "zh")).toBe(false); // same language, nothing translated
  expect(hasTranslatedLine([seg({ translation: tr(null, "pending") })], "me", "zh")).toBe(false);
  expect(hasTranslatedLine([seg({ state: "partial", translation: tr("你好") })], "me", "zh")).toBe(false);
  expect(hasTranslatedLine([seg({ speaker: { id: "me", display_name: "Me", role: "patient" }, translation: tr("你好") })], "me", "zh")).toBe(false);
  expect(hasTranslatedLine([seg({ translation: tr("Hello", "ready", "en") })], "me", "zh")).toBe(false);
  expect(hasTranslatedLine([seg({ translation: tr("你好") })], "me", "zh")).toBe(true);
});

function play(events: NudgeEvent[]) {
  return events.reduce(nudgeReducer, initialNudge());
}

test("Listen to Kiro is offered once after the first translation, once more on a repeat request, then never", () => {
  const t0 = 1_000;
  const due = t0 + NUDGE_DELAY_MS;
  // Not before the delay, and not while ineligible (Listen already on, captions off, same language).
  expect(play([{ type: "translated", at: t0 }, { type: "tick", now: due - 1, eligible: true }]).open).toBe(false);
  expect(play([{ type: "translated", at: t0 }, { type: "tick", now: due, eligible: false }]).open).toBe(false);
  const first = play([{ type: "translated", at: t0 }, { type: "tick", now: due, eligible: true }]);
  expect(first).toMatchObject({ open: true, shown: 1 });
  // A later translation does not move the timer or reopen it.
  const accepted = [first, { type: "accept" } as const, { type: "translated", at: due + 5000 } as const, { type: "tick", now: due + 99999, eligible: true } as const]
    .slice(1)
    .reduce(nudgeReducer, first);
  expect(accepted.open).toBe(false);
  // Asking to repeat offers it a second time, and no more after that.
  const second = nudgeReducer({ ...first, open: false }, { type: "asked", eligible: true });
  expect(second).toMatchObject({ open: true, shown: 2 });
  expect(nudgeReducer({ ...second, open: false }, { type: "asked", eligible: true }).open).toBe(false);
  // "Not now" keeps it quiet for the rest of the call.
  const quiet = nudgeReducer(first, { type: "dismiss" });
  expect(nudgeReducer(quiet, { type: "asked", eligible: true }).open).toBe(false);
  // Turning Listen on elsewhere closes an open offer.
  expect(nudgeReducer(first, { type: "ineligible" }).open).toBe(false);
  // A request before any translation (same language) still offers nothing when ineligible.
  expect(nudgeReducer(initialNudge(), { type: "asked", eligible: false }).open).toBe(false);
});
