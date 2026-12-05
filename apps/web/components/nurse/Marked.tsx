"use client";
// Quiet provenance for uncertain words: a dotted underline on the uncertain spans (no banners, no percentages).
import { Fragment } from "react";

const TIP = "Kiro wasn't sure about this part";

export function Marked({ text, spans, whole }: { text: string; spans?: string[] | null; whole?: boolean }) {
  const list = (spans ?? []).map((s) => s.replace(/^check:\s*/i, "").trim()).filter((s) => s.length > 0 && text.includes(s));
  if (!list.length)
    return whole ? (
      <span className="underline decoration-dotted decoration-muted underline-offset-4" title={TIP}>
        {text}
      </span>
    ) : (
      <>{text}</>
    );
  const esc = list.map((s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).sort((a, b) => b.length - a.length);
  const parts = text.split(new RegExp(`(${esc.join("|")})`, "g"));
  return (
    <>
      {parts.map((p, i) =>
        list.includes(p) ? (
          <span key={i} className="underline decoration-dotted decoration-muted underline-offset-4" title={TIP} data-uncertain="">
            {p}
          </span>
        ) : (
          <Fragment key={i}>{p}</Fragment>
        ),
      )}
    </>
  );
}
