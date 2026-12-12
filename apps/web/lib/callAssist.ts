import type { TranscriptSegment } from "@kiro/contracts";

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
