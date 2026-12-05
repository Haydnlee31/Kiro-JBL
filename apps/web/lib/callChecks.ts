// Which patient captions to raise in the staff call's Kiro panel: translations the server flagged. Number and negation
// mismatches come from deterministic cross-checks of the original against the translation; "unclear" is the
// translator's own clarification flag. Pure, so it can be unit-tested.
import type { TranscriptSegment } from "@kiro/contracts";

export type CaptionCheck = {
  segment: TranscriptSegment;
  kind: "number" | "negation" | "unclear";
  spans: string[];
};

export const CHECK_TITLE: Record<CaptionCheck["kind"], string> = {
  number: "A number differs in translation",
  negation: "Yes / no may be flipped",
  unclear: "Translation unsure",
};

/** Patient captions whose translation the server flagged: deterministic number/negation cross-checks first. */
export function captionChecks(segments: TranscriptSegment[], myId: string): CaptionCheck[] {
  const out: CaptionCheck[] = [];
  for (const seg of segments) {
    if (seg.speaker?.id === myId || (seg.state !== "final" && seg.state !== "corrected")) continue;
    const tr = seg.translation;
    if (!tr || tr.status !== "ready" || !tr.text || tr.target_language === seg.language) continue;
    const spans = tr.uncertain_spans ?? [];
    const kind: CaptionCheck["kind"] | null = spans.includes("check:number_mismatch")
      ? "number"
      : spans.includes("check:negation_mismatch")
        ? "negation"
        : tr.clarification_needed
          ? "unclear"
          : null;
    if (!kind) continue;
    out.push({ segment: seg, kind, spans: spans.filter((x) => !x.startsWith("check:")) });
  }
  return out;
}

