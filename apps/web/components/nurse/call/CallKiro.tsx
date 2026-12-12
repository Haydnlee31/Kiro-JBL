"use client";
// Right glass panel on a staff call: Kiro's live work, staff only. Ordered by urgency: things to check now (caption
// translations whose numbers or negation don't line up), an appointment request ready to send, then the running summary.
// One tap sends an offer; nothing is sent or booked by Kiro on its own.
import { CalendarPlus, Check, Lock, ScrollText, Send, TriangleAlert, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import type { Insights, Suggestion } from "@kiro/contracts";
import { api, ApiError } from "@/lib/api";
import { agoShort, personName, slotParts, toolVerb } from "@/lib/format";
import { KiroAvatar } from "../../brand/KiroAvatar";
import { cx } from "../../ui";
import { isOpenSuggestion } from "../Suggestions";
import { CHECK_TITLE, type CaptionCheck } from "@/lib/callChecks";
import s from "./CallPanels.module.css";

export function CallKiro({
  callId,
  canSchedule,
  callStartedAt,
  patientName,
  checks,
  insights,
  suggestions,
  onSuggestion,
  sendSuggestion,
  dismissSuggestion,
  onChecked,
  onJump,
  open,
  onClose,
}: {
  callId: string;
  canSchedule: boolean;
  /** When this call began: anything Kiro produced before it belongs to an earlier conversation and is labelled so. */
  callStartedAt: string;
  patientName: string;
  checks: CaptionCheck[];
  insights: Insights | null;
  suggestions: Suggestion[];
  onSuggestion: (s: Suggestion) => void;
  sendSuggestion?: (s: Suggestion) => Promise<Suggestion>;
  dismissSuggestion?: (s: Suggestion) => Promise<Suggestion>;
  /** The nurse asked again and the line is settled: drop it from the open checks. */
  onChecked: (segmentId: string) => void;
  onJump: (segmentId: string) => void;
  open: boolean;
  onClose: () => void;
}) {
  const live = suggestions.filter(isOpenSuggestion).slice(0, 2);
  // A booking that just completed stays visible for a while, so the nurse sees the outcome before moving on.
  const recent = suggestions.filter((x) => x.status === "booked" && Date.now() - new Date(x.updated_at).getTime() < 10 * 60_000).slice(0, 1);
  const offers = [...live, ...recent];
  const quiet = checks.length === 0 && offers.length === 0 && !hasSummary(insights);
  // Count every check ever shown, so confirming one (it leaves the list) doesn't read as new work.
  const [seen] = useState(() => new Set<string>());
  checks.forEach((c) => seen.add(c.segment.id));
  const thinking = usePulse(`${insights?.revision ?? 0}|${seen.size}|${offers.map((x) => x.id + x.status).join()}`);
  return (
    <aside className={cx(s.panel, s.right)} data-open={open || undefined} aria-label="Kiro, staff only" data-testid="call-kiro" tabIndex={-1}>
      <header className={s.head}>
        <KiroAvatar size={26} state={thinking ? "thinking" : "listening"} />
        <h2 className={s.title}>Kiro</h2>
        <span className={s.staff}>
          <Lock aria-hidden size={11} strokeWidth={2.4} /> Staff only
        </span>
        <button type="button" className={s.close} onClick={onClose} aria-label="Close Kiro panel">
          <X aria-hidden size={18} />
        </button>
      </header>
      <div className={s.scroll}>
        {quiet && <Idle patientName={patientName} canSchedule={canSchedule} />}
        {checks.length > 0 && (
          <section className={s.section} aria-labelledby="kiro-checks">
            <h3 id="kiro-checks" className={s.label}>
              Check with {patientName} <span className={s.count}>{checks.length}</span>
            </h3>
            <ul className={s.stack} role="list">
              {checks.map((c) => (
                <li key={c.segment.id}>
                  <CheckCard check={c} onJump={() => onJump(c.segment.id)} onDone={() => onChecked(c.segment.id)} />
                </li>
              ))}
            </ul>
          </section>
        )}

        {offers.length > 0 && (
          <section className={s.section} aria-labelledby="kiro-offers">
            <h3 id="kiro-offers" className={s.label}>Appointment</h3>
            <div className={s.stack}>
              {offers.map((x) => (
                <OfferCard key={x.id} s={x} callStartedAt={callStartedAt} patientName={patientName} onUpdate={onSuggestion} send={sendSuggestion} dismiss={dismissSuggestion} />
              ))}
            </div>
          </section>
        )}

        {!quiet && (
          <section className={s.section} aria-labelledby="kiro-summary">
            {/* Insights are per conversation: until Kiro summarises this call, what it holds is from before it. */}
            <h3 id="kiro-summary" className={s.label}>{!hasSummary(insights) || insights?.call_id === callId ? "So far" : "Before this call"}</h3>
            <Summary insights={insights} />
          </section>
        )}
      </div>
    </aside>
  );
}

const hasSummary = (i: Insights | null) => !!i && i.status !== "empty" && (!!i.summary || i.key_points.length > 0);

/** Before Kiro has anything to show: say what will appear here, so the empty panel reads as "listening", not broken. */
function Idle({ patientName, canSchedule }: { patientName: string; canSchedule: boolean }) {
  return (
    <div className={s.idle} data-testid="call-summary-empty">
      <KiroAvatar size={64} state="listening" />
      <p className={s.idleTitle}>
        <span className={s.sheen}>Listening</span>
      </p>
      <ul className={s.idleList}>
        <li>
          <TriangleAlert aria-hidden size={15} data-tone="warn" />
          Lines to check with {patientName}, if a number or a yes / no may not match the translation
        </li>
        {canSchedule && (
          <li>
            <CalendarPlus aria-hidden size={15} />
            Appointment requests for the Kiro calendar
          </li>
        )}
        <li>
          <ScrollText aria-hidden size={15} />A running summary of the call
        </li>
      </ul>
    </div>
  );
}

function CheckCard({ check, onJump, onDone }: { check: CaptionCheck; onJump: () => void; onDone: () => void }) {
  const seg = check.segment;
  const tr = seg.translation!;
  return (
    <article className={cx(s.card, s.check)} data-testid="call-check" data-kind={check.kind}>
      <button type="button" className={s.checkMain} onClick={onJump}>
        <span className={s.checkHead}>
          <TriangleAlert aria-hidden size={15} strokeWidth={2.2} />
          {CHECK_TITLE[check.kind]}
        </span>
        <span className={s.pair}>
          <span className={s.k}>Said</span>
          <span className={s.v} lang={seg.language}>{seg.text}</span>
          <span className={s.k}>Shown as</span>
          <span className={s.v} lang={tr.target_language}>
            <Highlighted text={tr.text ?? ""} spans={check.spans} />
          </span>
        </span>
        <span className={s.hint}>
          Ask again before acting on it
          <span className="block opacity-75">Tap to see the line</span>
        </span>
        <span className="sr-only">. Show this line in the captions.</span>
      </button>
      <button type="button" className={s.done} onClick={onDone} aria-label="Checked with the patient">
        <Check aria-hidden size={14} strokeWidth={2.6} />
        Checked
      </button>
    </article>
  );
}

function Highlighted({ text, spans }: { text: string; spans: string[] }) {
  const list = spans.filter((x) => x && text.includes(x));
  if (!list.length) return <>{text}</>;
  const esc = list.map((x) => x.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).sort((a, b) => b.length - a.length);
  return (
    <>
      {text.split(new RegExp(`(${esc.join("|")})`, "g")).map((part, i) =>
        list.includes(part) ? (
          <mark key={i} className={cx(s.hit, "bg-transparent")}>
            {part}
          </mark>
        ) : (
          <span key={i}>{part}</span>
        ),
      )}
    </>
  );
}

const SOURCE: Record<Suggestion["trigger_source"], string> = {
  call: "heard on this call",
  chat: "from chat",
  companion: "from Kiro Companion",
  family_companion: "from a family companion",
  staff: "asked by staff",
};

/** True for a moment whenever `key` changes after the first render: the header orb "thinks" as new work lands. */
function usePulse(key: string, ms = 1600) {
  const [on, setOn] = useState(false);
  const last = useRef(key);
  useEffect(() => {
    if (key === last.current) return;
    last.current = key;
    setOn(true);
    const t = setTimeout(() => setOn(false), ms);
    return () => clearTimeout(t);
  }, [key, ms]);
  return on;
}

/** Re-render on a slow tick so relative times ("2 min ago") stay true while the call goes on. */
function useNow(ms = 15_000) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), ms);
    return () => clearInterval(t);
  }, [ms]);
  return now;
}

function OfferCard({
  s: sug,
  callStartedAt,
  patientName,
  onUpdate,
  send,
  dismiss,
}: {
  s: Suggestion;
  callStartedAt: string;
  patientName: string;
  onUpdate: (s: Suggestion) => void;
  send?: (s: Suggestion) => Promise<Suggestion>;
  dismiss?: (s: Suggestion) => Promise<Suggestion>;
}) {
  const [busy, setBusy] = useState<null | "send" | "dismiss">(null);
  const [err, setErr] = useState<string | null>(null);
  const now = useNow();
  const who = personName(patientName) || "the patient";
  const when = sug.starts_at ? slotParts(sug.starts_at, sug.ends_at, sug.timezone) : null;
  const prev = sug.previous_starts_at ? slotParts(sug.previous_starts_at, null, sug.timezone) : null;
  const d = sug.starts_at ? new Date(sug.starts_at) : null;
  const dow = d ? new Intl.DateTimeFormat("en-SG", { timeZone: sug.timezone, weekday: "short" }).format(d).toUpperCase() : "";
  const day = d ? new Intl.DateTimeFormat("en-SG", { timeZone: sug.timezone, day: "numeric" }).format(d) : "";
  // "Heard on this call" only for what was heard on this one; an older request says where and when it came from.
  const thisCall = sug.trigger_source === "call" && new Date(sug.created_at).getTime() >= new Date(callStartedAt).getTime();
  const source = thisCall ? SOURCE.call : `${sug.trigger_source === "call" ? "from an earlier call" : SOURCE[sug.trigger_source] ?? "from Kiro"} · ${agoShort(sug.created_at, now)}`;
  const headline = sug.rationale.split(/\s+(?=Proposed:|Proposed slot:|Suggested:)/)[0].trim() || sug.rationale;

  async function run(kind: "send" | "dismiss") {
    setBusy(kind);
    setErr(null);
    try {
      const next = kind === "send" ? await (send ? send(sug) : api.sendSuggestion(sug.id, sug.revision, null)) : await (dismiss ? dismiss(sug) : api.dismissSuggestion(sug.id, sug.revision));
      onUpdate(next);
    } catch (e) {
      if (e instanceof ApiError) {
        setErr(e.code === "revision_conflict" ? "Kiro just updated this. Check it and send again." : e.code === "slot_taken" ? "That time was just taken. Kiro is finding another." : e.message);
        if (e.status === 409) void api.suggestions(sug.conversation_id).then((xs) => xs.forEach(onUpdate)).catch(() => {});
      } else setErr("Couldn't send. Try again.");
    } finally {
      setBusy(null);
    }
  }

  return (
    <article className={cx(s.card, s.offer)} data-testid="suggestion-card" data-status={sug.status} aria-label={`${toolVerb(sug.tool)} suggestion`}>
      {/* The section is already "Appointment": name the action only when it isn't a plain new booking. */}
      <div className={s.offerHead}>
        {sug.tool !== "book" && (
          <>
            <span>{toolVerb(sug.tool)}</span>
            <span aria-hidden>·</span>
          </>
        )}
        <span className={sug.tool === "book" ? "first-letter:uppercase" : undefined} data-testid="suggestion-source">
          {source}
        </span>
      </div>
      <p className={s.why} data-testid="suggestion-rationale">{headline}</p>
      {sug.trigger_quote && <p className={s.quote}>“{sug.trigger_quote}”</p>}
      {when && sug.tool !== "cancel" && (
        <div className={s.slot}>
          <span className={s.tile} aria-hidden>
            <small>{dow}</small>
            <b>{day}</b>
          </span>
          <span className={s.visitText}>
            {when.day} · {when.time}
            <span>{[sug.clinician, sug.location].filter(Boolean).join(" · ")}</span>
            {prev && <span className={s.prev}>was {prev.day}, {prev.time}</span>}
          </span>
        </div>
      )}
      {sug.status === "pending" ? (
        <>
          <button type="button" className={s.send} onClick={() => void run("send")} disabled={!!busy || (!sug.starts_at && sug.tool !== "cancel")} data-testid="send-suggestion">
            {busy === "send" ? <span aria-hidden className="size-4 animate-spin rounded-full border-2 border-current border-t-transparent" /> : <Send aria-hidden size={16} />}
            Send to {who}
          </button>
          <div className={s.quiet}>
            <button type="button" onClick={() => void run("dismiss")} disabled={!!busy} data-testid="dismiss-suggestion">
              Not now
            </button>
          </div>
        </>
      ) : (
        <p className={s.state} data-tone={sug.status === "booked" ? "good" : undefined} role="status" data-testid="suggestion-status" data-status={sug.status}>
          {sug.status === "offered" ? (
            <span className={s.sheen}>Sent · waiting for {who} to accept</span>
          ) : sug.status === "accepted" ? (
            <span className={s.sheen}>{who} accepted · booking</span>
          ) : (
            <>
              <Check aria-hidden size={15} strokeWidth={2.6} /> {sug.tool === "cancel" ? "Cancelled in Kiro" : "Booked in Kiro"}
            </>
          )}
        </p>
      )}
      {err && <p className={s.error} role="alert">{err}</p>}
    </article>
  );
}

function Summary({ insights }: { insights: Insights | null }) {
  const now = useNow();
  const [fresh, setFresh] = useState(false);
  const rev = useRef(insights?.revision ?? 0);
  useEffect(() => {
    const r = insights?.revision ?? 0;
    if (r > rev.current) {
      rev.current = r;
      setFresh(true);
      const t = setTimeout(() => setFresh(false), 1400);
      return () => clearTimeout(t);
    }
  }, [insights?.revision]);
  const items = useMemo(
    () => [
      ...(insights?.concerns ?? []).map((t) => ({ t, kind: "watch" })),
      ...(insights?.follow_ups ?? []).map((t) => ({ t, kind: "follow" })),
    ].slice(0, 5),
    [insights],
  );
  if (!insights || !hasSummary(insights))
    return (
      <p className={s.empty} data-testid="call-summary-empty">
        <span className={s.sheen}>Listening</span> · a running summary appears here as you talk.
      </p>
    );
  return (
    <div data-testid="call-summary">
      <p className={s.summary} data-fresh={fresh || undefined}>
        {insights.summary || insights.key_points.join(" ")}
      </p>
      {items.length > 0 && (
        <ul className={s.points}>
          {items.map((x, i) => (
            <li key={i} data-kind={x.kind}>
              <span className="sr-only">{x.kind === "watch" ? "Watch: " : "Follow up: "}</span>
              {x.t}
            </li>
          ))}
        </ul>
      )}
      {insights.updated_at && <p className={s.updated}>Updated {agoShort(insights.updated_at, now)}</p>}
    </div>
  );
}
