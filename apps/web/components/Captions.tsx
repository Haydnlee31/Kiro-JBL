"use client";
// Live machine captions. Partial captions are visibly provisional; the final updates the same utterance (keyed by
// segment id, ordered by utterance_seq). Only FINAL captions are announced to assistive technology.
import { AlertTriangle, Check, CheckCheck, CircleHelp, Flag, Hand, PencilLine, Repeat2, Scissors, Snail } from "lucide-react";
import { type ReactNode, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { Readback, TranscriptSegment } from "@kiro/contracts";
import { api } from "@/lib/api";
import type { Cue } from "@/lib/store";
import { cx } from "./ui";

/**
 * Display receipts: report the OTHER person's final captions once they have been rendered while this tab is
 * visible. This proves display, not understanding (the read-back handshake covers understanding).
 */
export function useReportShown(callId: string | null | undefined, segments: TranscriptSegment[], myId: string, enabled = true) {
  const reported = useRef(new Set<string>());
  useEffect(() => {
    if (!callId || !enabled) return;
    const t = setTimeout(() => {
      if (typeof document !== "undefined" && document.visibilityState !== "visible") return;
      const ids = segments
        .filter((s) => s.speaker?.id !== myId && (s.state === "final" || s.state === "corrected") && !s.shown_to_listener_at)
        .filter((s) => !reported.current.has(s.id))
        .map((s) => s.id)
        .slice(-50);
      if (!ids.length) return;
      ids.forEach((id) => reported.current.add(id));
      void api.captionsShown(callId, ids).catch(() => ids.forEach((id) => reported.current.delete(id)));
    }, 700);
    return () => clearTimeout(t);
  }, [callId, segments, myId, enabled]);
}

/** The most recent cue from the other person in this call (shown for 10 s). */
export function useIncomingCue(cues: Cue[], callId: string | null | undefined, myId: string): Cue | null {
  const [, force] = useState(0);
  const latest = [...cues].reverse().find((c) => c.call_id === callId && c.from_user_id !== myId) ?? null;
  const fresh = latest && Date.now() - new Date(latest.at).getTime() < 10_000 ? latest : null;
  useEffect(() => {
    if (!fresh) return;
    const t = setTimeout(() => force((n) => n + 1), 10_000 - (Date.now() - new Date(fresh.at).getTime()) + 50);
    return () => clearTimeout(t);
  }, [fresh]);
  return fresh;
}

export const CUE_TEXT: Record<Cue["kind"], { en: string; zh: string; icon: ReactNode }> = {
  repeat: { en: "Please say that again", zh: "请再说一遍", icon: <Repeat2 aria-hidden className="size-5" /> },
  slower: { en: "Slower, please", zh: "请说慢一点", icon: <Snail aria-hidden className="size-5" /> },
  wait: { en: "One moment, please", zh: "请稍等", icon: <Hand aria-hidden className="size-5" /> },
};

export function CueToast({ cue, who, zh }: { cue: Cue | null; who: string; zh?: boolean }) {
  if (!cue) return null;
  const c = CUE_TEXT[cue.kind];
  return (
    <div role="status" aria-live="assertive" data-testid="cue-toast" data-kind={cue.kind} className="anim-in flex items-center gap-2 rounded-md bg-warn-soft px-3 py-2 text-[16px] font-medium text-ink">
      {c.icon}
      <span>
        {who}: {zh ? c.zh : c.en}
      </span>
    </div>
  );
}

export function CueButtons({ callId, kinds, zh, size = "lg" }: { callId: string; kinds: Cue["kind"][]; zh?: boolean; size?: "lg" | "md" }) {
  const [sent, setSent] = useState<Cue["kind"] | null>(null);
  const [busy, setBusy] = useState(false);
  async function send(k: Cue["kind"]) {
    if (busy) return;
    setBusy(true);
    try {
      await api.sendCue(callId, k);
      setSent(k);
      setTimeout(() => setSent(null), 2500);
    } catch {
      /* rate-limited or call ended: no-op */
    } finally {
      setTimeout(() => setBusy(false), 2000);
    }
  }
  return (
    <div className={cx("grid gap-2", kinds.length > 1 ? "grid-cols-2" : "grid-cols-1")}>
      {kinds.map((k) => (
        <button
          key={k}
          type="button"
          onClick={() => void send(k)}
          disabled={busy}
          data-testid={`cue-${k}`}
          className={cx(
            "inline-flex items-center justify-center gap-2 rounded-md border border-line-strong bg-surface font-medium text-ink hover:bg-sunken disabled:opacity-60",
            size === "lg" ? "min-h-12 px-3 text-[16px]" : "h-9 px-2.5 text-sm",
          )}
        >
          {sent === k ? <Check aria-hidden className="size-5 text-accent" /> : CUE_TEXT[k].icon}
          {sent === k ? (zh ? "已发送" : "Sent") : zh ? CUE_TEXT[k].zh : CUE_TEXT[k].en}
        </button>
      ))}
    </div>
  );
}

export function segmentIndicators(s: TranscriptSegment, zh = false) {
  const out: { key: string; icon: ReactNode; label: string; tone: "neutral" | "warn" }[] = [];
  if (s.state === "partial") out.push({ key: "p", icon: null, label: zh ? "识别中…" : "Listening…", tone: "neutral" });
  if (s.state === "corrected")
    out.push({ key: "c", icon: <PencilLine aria-hidden className="size-3.5" />, label: zh ? "已由护士更正" : "Corrected", tone: "neutral" });
  if (s.uncertainty_reasons.length > 0 && s.state !== "gap")
    out.push({ key: "u", icon: <CircleHelp aria-hidden className="size-3.5" />, label: zh ? "可能不准确" : "Uncertain", tone: "warn" });
  if (s.translation?.clarification_needed)
    out.push({
      key: "cl",
      icon: <AlertTriangle aria-hidden className="size-3.5" />,
      label: zh ? "需要确认" : "Needs clarification",
      tone: "warn",
    });
  if (s.flagged) out.push({ key: "f", icon: <Flag aria-hidden className="size-3.5" />, label: zh ? "已标记" : "Flagged", tone: "warn" });
  return out;
}

export function Indicator({ icon, label, tone }: { icon: ReactNode; label: string; tone: "neutral" | "warn" }) {
  return (
    <span
      className={cx(
        "inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[13px] font-medium",
        tone === "warn" ? "bg-warn-soft text-warn" : "bg-sunken text-ink-2",
      )}
    >
      {icon}
      {label}
    </span>
  );
}

export function GapMarker({ zh }: { zh?: boolean }) {
  return (
    <div className="flex items-center gap-2 py-1 text-[14px] text-muted" data-testid="caption-gap">
      <Scissors aria-hidden className="size-4" />
      <span>{zh ? "部分通话没有字幕" : "Part of the call was not captioned"}</span>
    </div>
  );
}

/** Keeps the list pinned to the bottom only while the reader is already near the bottom (stable scrolling). */
export function useStickyScroll<T extends HTMLElement>(dep: unknown) {
  const ref = useRef<T>(null);
  const pinned = useRef(true);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const onScroll = () => {
      pinned.current = el.scrollHeight - el.scrollTop - el.clientHeight < 64;
    };
    el.addEventListener("scroll", onScroll, { passive: true });
    return () => el.removeEventListener("scroll", onScroll);
  }, []);
  useLayoutEffect(() => {
    const el = ref.current;
    if (el && pinned.current) el.scrollTop = el.scrollHeight;
  }, [dep]);
  return ref;
}

/** Polite live region that only ever receives finalized caption text. */
export function FinalCaptionAnnouncer({ segments, speakerName }: { segments: TranscriptSegment[]; speakerName: (s: TranscriptSegment) => string }) {
  const [text, setText] = useState("");
  const announced = useRef(new Set<string>());
  useEffect(() => {
    const fresh = segments.filter(
      (s) => (s.state === "final" || s.state === "corrected") && !announced.current.has(`${s.id}:${s.revision}`),
    );
    if (!fresh.length) return;
    fresh.forEach((s) => announced.current.add(`${s.id}:${s.revision}`));
    const last = fresh[fresh.length - 1];
    setText(`${speakerName(last)}: ${last.translation?.text ?? last.text}`);
  }, [segments, speakerName]);
  return (
    <div className="sr-only" aria-live="polite" aria-atomic="true" data-testid="caption-announcer">
      {text}
    </div>
  );
}

/** Patient-side read-back card: big, explicit, two choices. */
function PatientReadback({ rb, zh }: { rb: Readback; zh: boolean }) {
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState(false);
  async function answer(r: "confirmed" | "unclear") {
    setBusy(r);
    setErr(false);
    try {
      await api.respondReadback(rb.id, r);
    } catch {
      setErr(true);
    } finally {
      setBusy(null);
    }
  }
  if (rb.status === "confirmed")
    return (
      <p className="mt-2 inline-flex items-center gap-1.5 text-[15px] font-medium text-accent-ink" data-testid="readback-done">
        <Check aria-hidden className="size-4" /> {zh ? "您已确认" : "You confirmed this"}
      </p>
    );
  if (rb.status === "unclear")
    return (
      <p className="mt-2 inline-flex items-center gap-1.5 text-[15px] font-medium text-warn" data-testid="readback-done">
        <Repeat2 aria-hidden className="size-4" /> {zh ? "已请护士再说一遍" : "You asked the nurse to say it again"}
      </p>
    );
  if (rb.status !== "pending") return null;
  return (
    <div className="mt-2 rounded-md border-2 border-accent bg-accent-soft p-3" data-testid="readback-card" role="group" aria-label={zh ? "请确认" : "Please confirm"}>
      <p className="text-[15px] font-medium text-ink">{zh ? "请确认您听到的重要信息：" : "Please confirm the important details:"}</p>
      <ul className="mt-2 flex flex-wrap gap-1.5">
        {rb.items.map((it) => (
          <li key={it} lang={rb.shown_language} className="rounded-full bg-surface px-3 py-1 text-[18px] font-semibold text-ink">
            {it}
          </li>
        ))}
      </ul>
      <div className="mt-3 grid grid-cols-2 gap-2">
        <button type="button" onClick={() => void answer("confirmed")} disabled={!!busy} data-testid="readback-confirm" className="inline-flex min-h-12 items-center justify-center gap-2 rounded-md bg-accent px-3 text-[17px] font-semibold text-white hover:bg-accent-hover disabled:opacity-60">
          <Check aria-hidden className="size-5" /> {zh ? "对，明白了" : "Yes, got it"}
        </button>
        <button type="button" onClick={() => void answer("unclear")} disabled={!!busy} data-testid="readback-unclear" className="inline-flex min-h-12 items-center justify-center gap-2 rounded-md border border-line-strong bg-surface px-3 text-[17px] font-semibold text-ink hover:bg-sunken disabled:opacity-60">
          <CircleHelp aria-hidden className="size-5" /> {zh ? "不清楚" : "Not sure"}
        </button>
      </div>
      {err && <p className="mt-2 text-[14px] text-danger">{zh ? "没有发送，请再试一次。" : "Not sent. Please try again."}</p>}
    </div>
  );
}

/** Status of my own caption on the other screen: shown, confirmed, unclear. */
export function OwnCaptionStatus({ s, rb, otherName, zh }: { s: TranscriptSegment; rb?: Readback; otherName: string; zh?: boolean }) {
  if (rb && rb.segment_revision === s.revision && rb.status !== "superseded") {
    if (rb.status === "confirmed")
      return (
        <span className="inline-flex items-center gap-1 text-[13px] font-medium text-accent-ink" data-testid="readback-status" data-status="confirmed">
          <CheckCheck aria-hidden className="size-3.5" /> {zh ? `${otherName}已确认` : `${otherName} confirmed`}
        </span>
      );
    if (rb.status === "unclear")
      return (
        <span className="inline-flex items-center gap-1 rounded-full bg-warn-soft px-2 py-0.5 text-[13px] font-medium text-warn" data-testid="readback-status" data-status="unclear">
          <CircleHelp aria-hidden className="size-3.5" /> {zh ? `${otherName}不清楚，请换个说法` : `${otherName} is unsure. Please rephrase`}
        </span>
      );
    return (
      <span className="text-[13px] text-muted" data-testid="readback-status" data-status="pending">
        {zh ? `等待${otherName}确认…` : `Waiting for ${otherName} to confirm…`}
      </span>
    );
  }
  if (s.shown_to_listener_at)
    return (
      <span className="inline-flex items-center gap-1 text-[13px] text-muted" data-testid="shown-receipt">
        <Check aria-hidden className="size-3.5" /> {zh ? `已显示给${otherName}` : `Shown to ${otherName}`}
      </span>
    );
  return null;
}

/** Patient-facing caption list (stacked: original, then translation). */
export function PatientCaptions({
  segments,
  myId,
  nurseName,
  zh,
  readbacks = {},
}: {
  segments: TranscriptSegment[];
  myId: string;
  nurseName: string;
  zh: boolean;
  readbacks?: Record<string, Readback>;
}) {
  const ref = useStickyScroll<HTMLDivElement>(segments);
  const name = (s: TranscriptSegment) => (s.speaker?.id === myId ? (zh ? "您" : "You") : nurseName);
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <FinalCaptionAnnouncer segments={segments} speakerName={name} />
      <div ref={ref} className="min-h-0 flex-1 overflow-y-auto px-1" data-testid="captions">
        {segments.length === 0 ? (
          <p className="py-6 text-center text-[16px] text-muted">
            {zh ? "说话时字幕会显示在这里。" : "Captions will appear here when someone speaks."}
          </p>
        ) : (
          <ol className="flex flex-col gap-3 pb-2">
            {segments.map((s) =>
              s.state === "gap" || s.state === "failed" ? (
                <li key={s.id}>
                  <GapMarker zh={zh} />
                </li>
              ) : (
                <li
                  key={s.id}
                  data-testid="caption"
                  data-state={s.state}
                  className={cx("rounded-md px-3 py-2", s.speaker?.id === myId ? "bg-sunken" : "border border-line bg-surface")}
                >
                  <div className="mb-1 flex flex-wrap items-center gap-1.5">
                    <span className="text-[14px] font-medium text-ink-2">{name(s)}</span>
                    {segmentIndicators(s, zh).map((i) => (
                      <Indicator key={i.key} icon={i.icon} label={i.label} tone={i.tone} />
                    ))}
                  </div>
                  <p lang={s.language} className={cx("text-[18px] leading-snug", s.state === "partial" ? "italic text-muted" : "text-ink")}>
                    {s.text || "…"}
                  </p>
                  {s.translation?.text && s.state !== "partial" && (
                    <p lang={s.translation.target_language} className="mt-1 text-[17px] leading-snug text-ink-2">
                      <span className="sr-only">{zh ? "机器翻译：" : "Machine translation: "}</span>
                      {s.translation.text}
                    </p>
                  )}
                  {s.translation?.status === "unavailable" && (
                    <p className="mt-1 text-[14px] text-muted">{zh ? "暂时没有翻译" : "Translation not available"}</p>
                  )}
                  {s.speaker?.id === myId ? (
                    <div className="mt-1">
                      <OwnCaptionStatus s={s} rb={readbacks[s.id]} otherName={zh ? "护士" : "the nurse"} zh={zh} />
                    </div>
                  ) : (
                    readbacks[s.id] &&
                    readbacks[s.id].listener_user_id === myId &&
                    readbacks[s.id].segment_revision === s.revision && <PatientReadback rb={readbacks[s.id]} zh={zh} />
                  )}
                </li>
              ),
            )}
          </ol>
        )}
      </div>
    </div>
  );
}
