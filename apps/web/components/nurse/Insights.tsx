"use client";
// Kiro's staff-only working notes for a conversation (Amendment B §2). Read-only; regenerated in the background.
import { useEffect, useState } from "react";
import type { Insights } from "@kiro/contracts";
import { agoShort } from "@/lib/format";
import { KiroAvatar } from "../brand/KiroAvatar";
import { Skeleton } from "../ui";

function useNow(ms = 10_000) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), ms);
    return () => clearInterval(t);
  }, [ms]);
  return now;
}

function List({ title, items, marker }: { title: string; items: string[]; marker: "dot" | "check" | "warn" }) {
  if (!items.length) return null;
  return (
    <section className="mt-4">
      <h4 className="mb-1.5 text-caption font-medium text-muted">{title}</h4>
      <ul className="flex flex-col gap-1.5">
        {items.map((t, i) => (
          <li key={i} className="flex gap-2.5 text-sm leading-relaxed text-ink-2">
            <span
              aria-hidden
              className={
                marker === "warn"
                  ? "mt-[7px] size-1.5 shrink-0 rounded-full bg-warn"
                  : marker === "check"
                    ? "mt-[6px] size-2 shrink-0 rounded-[3px] border-[1.5px] border-line-strong"
                    : "mt-[8px] size-1 shrink-0 rounded-full bg-ink-2/50"
              }
            />
            <span>{t}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

export function InsightsSection({ insights, loading }: { insights: Insights | null; loading: boolean }) {
  const now = useNow();
  if (loading && !insights)
    return (
      <div className="rounded-xl border border-line bg-surface p-4">
        <Skeleton lines={4} />
      </div>
    );
  if (!insights || insights.status === "empty" || (!insights.summary && !insights.key_points.length))
    return (
      <p className="rounded-xl border border-dashed border-line-strong px-4 py-4 text-sm leading-relaxed text-muted" data-testid="insights-empty">
        Notes appear here as the conversation goes on: a running summary, key points and follow-ups.
      </p>
    );
  return (
    <article className="rounded-xl border border-line bg-surface p-4 shadow-card" data-testid="insights" aria-label="Kiro's notes">
      {insights.summary && <p className="text-[15px] leading-relaxed text-ink">{insights.summary}</p>}
      <List title="Key points" items={insights.key_points} marker="dot" />
      <List title="Follow up" items={insights.follow_ups} marker="check" />
      <List title="Watch" items={insights.concerns} marker="warn" />
      <footer className="mt-4 flex items-center gap-1.5 border-t border-line pt-3 text-[12px] text-muted">
        <KiroAvatar size={14} />
        <span>Kiro&apos;s notes · staff only</span>
        {insights.updated_at && (
          <>
            <span aria-hidden className="text-faint">
              ·
            </span>
            <span data-testid="insights-updated">updated {agoShort(insights.updated_at, now)}</span>
          </>
        )}
      </footer>
    </article>
  );
}
