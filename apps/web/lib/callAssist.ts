// Rules for the two quality-of-life helpers on a human call. Pure so they can be unit tested.
//
// 1. Captions are on by default. When a call goes live, each person's own screen records their caption consent
//    once, if they have never chosen (consent is null). A choice already made (true or false) is never changed, so
//    turning captions off sticks for the rest of the call. The screen shows a "Captions on · nothing is recorded"
//    notice with one-tap Turn off. Captions still only run while BOTH people consent.
// 2. "Listen to Kiro" is offered gently: only when the other person speaks a different language, Listen is off,
//    captions are on, once a few seconds after the first translated sentence, and once more if the person asks the
//    other to repeat or slow down. At most twice per call; "Not now" keeps it quiet for the rest of the call.
import type { Call, TranscriptSegment } from "@kiro/contracts";

export type CallRole = "patient" | "staff";

const LIVE = new Set(["accepted", "active", "reconnecting"]);

export function myCaptionConsent(call: Pick<Call, "patient_consent" | "staff_consent">, role: CallRole) {
  return role === "patient" ? call.patient_consent : call.staff_consent;
}

/** Whether this screen should record the default "captions on" choice for its own person now. */
export function shouldAutoConsent(
  call: Pick<Call, "id" | "status" | "patient_consent" | "staff_consent">,
  role: CallRole,
  captionsAllowed: boolean,
  alreadyTried: ReadonlySet<string>,
) {
  return (
    LIVE.has(call.status) &&
    captionsAllowed &&
    myCaptionConsent(call, role) == null &&
    !alreadyTried.has(`${call.id}:${role}`)
  );
}

/** Whether a sentence from the other person has been shown translated into my language yet. */
export function hasTranslatedLine(segments: readonly TranscriptSegment[], myId: string, lang: string): boolean {
  return segments.some((s) => {
    if (s.speaker?.id === myId || s.state === "partial" || s.state === "gap" || s.state === "failed") return false;
    const tr = s.translation;
    return tr?.status === "ready" && !!tr.text && tr.target_language === lang && tr.target_language !== s.language;
  });
}

export interface NudgeState {
  shown: number;
  quiet: boolean;
  open: boolean;
  /** When the automatic offer becomes due (first translated sentence + delay); null until then. */
  dueAt: number | null;
}

export const NUDGE_DELAY_MS = 3000;
export const NUDGE_MAX = 2;

export const initialNudge = (): NudgeState => ({ shown: 0, quiet: false, open: false, dueAt: null });

export type NudgeEvent =
  | { type: "translated"; at: number }
  | { type: "tick"; now: number; eligible: boolean }
  | { type: "asked"; eligible: boolean }
  | { type: "accept" }
  | { type: "dismiss" }
  | { type: "ineligible" };

/** `eligible`: different languages, Listen is available and off, captions on. */
export function nudgeReducer(s: NudgeState, e: NudgeEvent): NudgeState {
  switch (e.type) {
    case "translated":
      return s.dueAt == null ? { ...s, dueAt: e.at + NUDGE_DELAY_MS } : s;
    case "tick":
      if (s.open || s.quiet || s.shown > 0 || s.dueAt == null || !e.eligible || e.now < s.dueAt) return s;
      return { ...s, open: true, shown: s.shown + 1 };
    case "asked":
      if (s.open || s.quiet || s.shown >= NUDGE_MAX || !e.eligible) return s;
      return { ...s, open: true, shown: s.shown + 1 };
    case "accept":
      return { ...s, open: false };
    case "dismiss":
      return { ...s, open: false, quiet: true };
    case "ineligible":
      return s.open ? { ...s, open: false } : s;
  }
}
