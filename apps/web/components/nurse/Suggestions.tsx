"use client";
// Kiro's proactive appointment suggestions (Amendment B §3). One staff tap ("Send to patient") is the approval; the
// patient's Accept books it and switches the reminders on. Live state arrives via `suggestion.updated`.
import { ArrowRight, CalendarCheck2, CalendarClock, CalendarX2, Check, Clock, MapPin, MessageSquareQuote, Phone, Send, Sparkles, UserRound, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { Slot, Suggestion } from "@kiro/contracts";
import { api, ApiError } from "@/lib/api";
import { agoShort, formatClock, personName, slotParts, toolVerb } from "@/lib/format";
import { KiroAvatar } from "../brand/KiroAvatar";
import { Badge, Button, Popover, cx } from "../ui";

/** The slot is shown as its own block, so drop a trailing "Proposed: …" sentence from the rationale. */
function headline(r: string) {
  const cut = r.split(/\s+(?=Proposed:|Proposed slot:|Suggested:)/)[0].trim();
  return cut || r;
}

const OPEN = new Set(["pending", "offered", "accepted"]);
export const isOpenSuggestion = (s: Suggestion) => OPEN.has(s.status);

interface Evidence {
  source?: string;
  role?: string;
  quote?: string;
  english?: string | null;
  at?: string;
}

export function SuggestionList({
  items,
  patientName,
  onUpdate,
  freshIds,
}: {
  items: Suggestion[];
  patientName: string;
  onUpdate: (s: Suggestion) => void;
  /** ids that arrived while this pane was open (gets a gentle highlight) */
  freshIds: Set<string>;
}) {
  const open = items.filter(isOpenSuggestion);
  // A closed suggestion stays visible for a short while so its outcome ("booked", "declined") is seen.
  const recent = items.filter((s) => !isOpenSuggestion(s) && Date.now() - new Date(s.updated_at).getTime() < 12 * 3600_000).slice(0, 3);
  if (!open.length && !recent.length)
    return (
      <div className="flex items-start gap-3 rounded-xl border border-dashed border-line-strong px-4 py-4" data-testid="suggestions-empty">
        <KiroAvatar size={24} />
        <p className="text-sm leading-relaxed text-muted">
          Kiro is listening. When anyone mentions booking, moving or cancelling an appointment, a ready-to-send proposal appears here.
        </p>
      </div>
    );
  return (
    <ul className="flex flex-col gap-3" data-testid="suggestions">
      {open.map((s) => (
        <li key={s.id}>
          <SuggestionCard s={s} patientName={patientName} onUpdate={onUpdate} fresh={freshIds.has(s.id)} />
        </li>
      ))}
      {recent.map((s) => (
        <li key={s.id}>
          <SuggestionCard s={s} patientName={patientName} onUpdate={onUpdate} fresh={false} />
        </li>
      ))}
    </ul>
  );
}

function SlotBlock({
  starts,
  ends,
  tz,
  clinician,
  location,
  previous,
  tool,
  strike,
}: {
  starts: string | null;
  ends: string | null;
  tz: string;
  clinician: string | null;
  location: string | null;
  previous: string | null;
  tool: Suggestion["tool"];
  strike?: boolean;
}) {
  const p = starts ? slotParts(starts, ends, tz) : null;
  const prev = previous ? slotParts(previous, null, tz) : null;
  const cancel = tool === "cancel";
  return (
    <div className="rounded-lg bg-sunken/70 px-3.5 py-3" data-testid="suggestion-slot">
      {cancel ? (
        <p className="flex items-center gap-2 text-[15px] font-semibold text-ink">
          <CalendarX2 aria-hidden className="size-4 text-muted" />
          Cancel {prev ? `${prev.day}, ${prev.time}` : "the appointment"}
        </p>
      ) : p ? (
        <>
          <div className="flex items-baseline gap-2">
            <p className={cx("text-[17px] font-semibold tracking-tight text-ink", strike && "text-muted line-through decoration-1")}>{p.day}</p>
            <p className={cx("nums text-[15px] font-medium text-ink-2", strike && "text-muted line-through decoration-1")}>{p.time}</p>
          </div>
          {prev && (
            <p className="mt-0.5 flex items-center gap-1.5 text-caption text-muted">
              <span className="line-through decoration-1">
                {prev.day}, {prev.time}
              </span>
              <ArrowRight aria-hidden className="size-3" />
              <span>{p.weekday}</span>
            </p>
          )}
        </>
      ) : (
        <p className="text-sm text-muted">No free time found yet</p>
      )}
      {(clinician || location) && !cancel && (
        <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-caption text-ink-2">
          {clinician && (
            <span className="inline-flex items-center gap-1">
              <UserRound aria-hidden className="size-3.5 text-muted" />
              {personName(clinician)}
            </span>
          )}
          {location && (
            <span className="inline-flex min-w-0 items-center gap-1">
              <MapPin aria-hidden className="size-3.5 shrink-0 text-muted" />
              <span className="truncate">{personName(location)}</span>
            </span>
          )}
        </div>
      )}
    </div>
  );
}

function Quote({ s }: { s: Suggestion }) {
  const ev = ((s.evidence ?? []) as Evidence[]).find((e) => e.quote) ?? null;
  const quote = ev?.quote ?? s.trigger_quote;
  if (!quote) return null;
  const english = ev?.english && ev.english !== quote ? ev.english : null;
  const companion = s.trigger_source === "companion" || s.trigger_source === "family_companion";
  const via = s.trigger_source === "call" ? "on the call" : companion ? "to Kiro Companion" : s.trigger_source === "staff" ? "" : "in chat";
  return (
    <figure className="mt-3 border-l-2 border-line-strong pl-3">
      <blockquote>
        <p className="line-clamp-3 text-sm text-ink">
          “{quote}”
        </p>
        {english && <p className="mt-0.5 line-clamp-3 text-caption text-muted">“{english}”</p>}
      </blockquote>
      {via && (
        <figcaption className="mt-1 inline-flex items-center gap-1 text-[12px] text-muted">
          {s.trigger_source === "call" ? <Phone aria-hidden className="size-3" /> : <MessageSquareQuote aria-hidden className="size-3" />}
          {s.requested_by === "patient" ? "Patient" : "You"} {via}
        </figcaption>
      )}
    </figure>
  );
}

export function SuggestionCard({
  s,
  patientName,
  onUpdate,
  fresh,
}: {
  s: Suggestion;
  patientName: string;
  onUpdate: (s: Suggestion) => void;
  fresh: boolean;
}) {
  const [busy, setBusy] = useState<null | "send" | "dismiss">(null);
  const [err, setErr] = useState<string | null>(null);
  const [slot, setSlot] = useState<Slot | null>(null);
  const [glow, setGlow] = useState(fresh);
  const lastRev = useRef(s.revision);
  useEffect(() => {
    if (!fresh) return;
    setGlow(true);
    const t = setTimeout(() => setGlow(false), 2600);
    return () => clearTimeout(t);
  }, [fresh]);
  // the proposal changed underneath (new evidence): drop a locally chosen alternative
  useEffect(() => {
    if (s.revision !== lastRev.current) {
      lastRev.current = s.revision;
      setSlot(null);
    }
  }, [s.revision]);

  const pending = s.status === "pending";
  const who = personName(patientName);
  const shown = slot
    ? { starts: slot.starts_at, ends: slot.ends_at, clinician: slot.clinician, location: slot.location }
    : { starts: s.starts_at, ends: s.ends_at, clinician: s.clinician, location: s.location };

  async function send() {
    setBusy("send");
    setErr(null);
    try {
      onUpdate(await api.sendSuggestion(s.id, s.revision, slot?.id ?? null));
    } catch (e) {
      if (e instanceof ApiError) {
        if (e.code === "revision_conflict") setErr("Kiro just updated this proposal. Check it and send again.");
        else if (e.code === "slot_taken") setErr("That time was just taken. Choose another time.");
        else setErr(e.message);
        if (e.status === 409) void api.suggestions(s.conversation_id).then((xs) => xs.forEach(onUpdate)).catch(() => {});
      } else setErr("Couldn't send. Try again.");
    } finally {
      setBusy(null);
    }
  }
  async function dismiss() {
    setBusy("dismiss");
    setErr(null);
    try {
      onUpdate(await api.dismissSuggestion(s.id, s.revision));
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Couldn't dismiss.");
    } finally {
      setBusy(null);
    }
  }

  const closed = !isOpenSuggestion(s);
  if (closed) return <ClosedSuggestion s={s} who={who} />;
  return (
    <article
      className={cx(
        "relative overflow-hidden rounded-xl border bg-surface shadow-card transition-[box-shadow,border-color] duration-500",
        glow ? "anim-pop border-transparent shadow-raised ring-2 ring-[color:var(--color-dawn-2)]/60" : "border-line",
        closed && "shadow-none",
      )}
      aria-label={`${toolVerb(s.tool)} suggestion`}
      data-testid="suggestion-card"
      data-status={s.status}
    >
      {pending && <span aria-hidden className="absolute inset-x-0 top-0 h-0.5 bg-dawn" />}
      <div className="p-4">
        <header className="flex items-center gap-2">
          <KiroAvatar size={20} state={pending ? "idle" : "idle"} />
          <span className="text-caption font-medium text-ink-2">{toolVerb(s.tool)}</span>
          <span aria-hidden className="text-faint">
            ·
          </span>
          <span className="text-caption text-muted">{agoShort(s.created_at)}</span>
          {!closed && s.status !== "pending" && (
            <Badge tone="neutral" size="sm" className="ml-auto">
              Sent
            </Badge>
          )}
        </header>

        <p className="mt-2.5 text-[15px] leading-snug font-medium text-ink" data-testid="suggestion-rationale">
          {headline(s.rationale)}
        </p>
        {pending && <Quote s={s} />}

        <div className="mt-3">
          <SlotBlock
            starts={shown.starts}
            ends={shown.ends}
            tz={s.timezone}
            clinician={shown.clinician}
            location={shown.location}
            previous={s.previous_starts_at}
            tool={s.tool}
            strike={s.status === "declined" || s.status === "failed" || s.status === "dismissed" || s.status === "expired"}
          />
          {slot && pending && (
            <p className="mt-1.5 text-caption text-muted">
              You changed the time.{" "}
              <button type="button" className="font-medium text-ink-2 underline underline-offset-2" onClick={() => setSlot(null)}>
                Use Kiro&apos;s
              </button>
            </p>
          )}
        </div>

        {pending ? (
          <div className="mt-4">
            <Button
              variant="primary"
              size="md"
              className="w-full"
              icon={<Send aria-hidden />}
              loading={busy === "send"}
              disabled={!!busy || (!shown.starts && s.tool !== "cancel")}
              onClick={() => void send()}
              data-testid="send-suggestion"
            >
              Send to {who || "patient"}
            </Button>
            <div className="mt-1.5 flex items-center justify-between">
              {s.tool !== "cancel" ? <ChangeTime s={s} current={slot?.id ?? s.slot_id} onPick={setSlot} /> : <span />}
              <Button variant="ghost" size="sm" disabled={!!busy} loading={busy === "dismiss"} onClick={() => void dismiss()} data-testid="dismiss-suggestion">
                Dismiss
              </Button>
            </div>
          </div>
        ) : (
          <SuggestionStatus
            s={s}
            who={who}
            action={
              s.status === "offered" ? (
                <Button variant="ghost" size="xs" className="-mr-2" disabled={!!busy} loading={busy === "dismiss"} onClick={() => void dismiss()} data-testid="withdraw-suggestion">
                  Withdraw
                </Button>
              ) : null
            }
          />
        )}
        {err && (
          <p className="mt-2 text-caption text-danger" role="alert">
            {err}
          </p>
        )}
      </div>
    </article>
  );
}

/** Outcome of a finished suggestion: one quiet row (the reminder plan stays visible for a fresh booking). */
function ClosedSuggestion({ s, who }: { s: Suggestion; who: string }) {
  const p = s.starts_at ? slotParts(s.starts_at, s.ends_at, s.timezone) : null;
  const fresh = Date.now() - new Date(s.updated_at).getTime() < 10 * 60_000;
  const outcome =
    s.status === "booked"
      ? s.tool === "cancel"
        ? "Cancelled"
        : "Booked"
      : s.status === "declined"
        ? `${who} declined`
        : s.status === "failed"
          ? "Not confirmed · Check the calendar"
          : s.status === "dismissed"
            ? s.sent_at
              ? "Withdrawn"
              : "Dismissed"
            : "Expired";
  const ok = s.status === "booked";
  return (
    <div className="flex items-start gap-3 rounded-xl border border-line bg-surface/60 px-3.5 py-2.5" data-testid="suggestion-card" data-status={s.status}>
      <span aria-hidden className={cx("mt-0.5 shrink-0", ok ? "text-success" : "text-muted")}>
        {ok ? <CalendarCheck2 className="size-4" /> : s.status === "declined" ? <X className="size-4" /> : <CalendarClock className="size-4" />}
      </span>
      <div className="min-w-0 flex-1" data-testid="suggestion-status" data-status={s.status}>
        <p className="truncate text-sm text-ink">
          <span className={cx("font-medium", ok ? "text-success" : "text-ink-2")}>{outcome}</span>
          {s.starts_at && s.tool !== "cancel" && (
            <span className="nums text-ink-2">
              {" "}
              · {p?.day}, {formatClock(s.starts_at, s.timezone)}
            </span>
          )}
        </p>
        {ok && fresh && s.reminder_plan.length > 0 && (
          <p className="nums mt-0.5 text-caption text-muted" data-testid="reminder-plan">
            Reminder plan ·{" "}
            {s.reminder_plan
              .map((r) => `${new Date(`${r.local_date}T00:00:00`).toLocaleDateString("en-SG", { weekday: "short" })} ${r.local_time.slice(0, 5)}`)
              .join(", ")}
          </p>
        )}
      </div>
      <span className="shrink-0 text-[12px] text-muted">{agoShort(s.updated_at)}</span>
    </div>
  );
}

function SuggestionStatus({ s, who, action }: { s: Suggestion; who: string; action?: React.ReactNode }) {
  const newer = (s.newer_request ?? null) as { quote?: string; english?: string; text?: string } | null;
  const line = (() => {
    switch (s.status) {
      case "offered":
        return (
          <span className="inline-flex items-center gap-2 text-ink-2">
            <span aria-hidden className="relative inline-flex size-2">
              <span className="anim-ring absolute inset-0 rounded-full bg-accent" />
              <span className="relative size-2 rounded-full bg-accent" />
            </span>
            Waiting for {who}…
          </span>
        );
      case "accepted":
        return (
          <span className="inline-flex items-center gap-2 text-ink-2">
            <Clock aria-hidden className="size-4 text-muted" /> Accepted · booking…
          </span>
        );
      case "booked":
        return (
          <span className="inline-flex items-center gap-2 font-medium text-success">
            <CalendarCheck2 aria-hidden className="size-4" /> Accepted · {s.tool === "cancel" ? "cancelled" : "booked"}
            {s.reminder_plan.length > 0 && " · reminders planned"}
          </span>
        );
      case "declined":
        return (
          <span className="inline-flex items-center gap-2 text-ink-2">
            <X aria-hidden className="size-4 text-muted" /> {who} declined this time
          </span>
        );
      case "failed":
        return (
          <span className="inline-flex items-center gap-2 text-ink-2">
            <CalendarClock aria-hidden className="size-4 text-muted" /> Slot was taken — Kiro proposed the next one
          </span>
        );
      case "dismissed":
        return <span className="text-muted">{s.sent_at ? "Offer withdrawn" : "Dismissed"}</span>;
      case "expired":
        return <span className="text-muted">Expired</span>;
      default:
        return null;
    }
  })();
  return (
    <div className="mt-3.5 border-t border-line pt-3" data-testid="suggestion-status" data-status={s.status}>
      <div className="flex min-h-8 items-center gap-2">
        <p className="min-w-0 flex-1 text-sm" role="status">
          {line}
        </p>
        {action}
      </div>
      {s.status === "offered" && s.sent_by && (
        <p className="mt-1 text-caption text-muted">
          Sent by {personName(s.sent_by.display_name)} {agoShort(s.sent_at)}
        </p>
      )}
      {newer && s.status === "offered" && (
        <p className="mt-2 rounded-md bg-warn-soft px-2.5 py-1.5 text-caption text-ink-2">
          {who} has since asked for something else{newer.english || newer.quote || newer.text ? `: “${newer.english ?? newer.quote ?? newer.text}”` : "."}
        </p>
      )}
      {s.status === "booked" && s.reminder_plan.length > 0 && (
        <ul className="mt-2 flex flex-col gap-1" data-testid="reminder-plan">
          {s.reminder_plan.map((r, i) => (
            <li key={i} className="flex items-center gap-2 text-caption text-ink-2">
              <Check aria-hidden className="size-3.5 text-success" />
              <span className="nums">
                Reminder {new Date(`${r.local_date}T00:00:00`).toLocaleDateString("en-SG", { weekday: "short", day: "numeric", month: "short" })},{" "}
                {r.local_time.slice(0, 5)}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function ChangeTime({ s, current, onPick }: { s: Suggestion; current: string | null; onPick: (slot: Slot | null) => void }) {
  const [more, setMore] = useState<Slot[] | null>(null);
  const [loading, setLoading] = useState(false);
  const options = [...s.alternatives, ...(more ?? []).filter((x) => x.available && x.id !== s.slot_id && !s.alternatives.some((a) => a.id === x.id))];
  return (
    <Popover
      align="start"
      label="Choose another time"
      className="w-72"
      trigger={(p) => (
        <Button {...p} variant="ghost" size="sm" icon={<CalendarClock aria-hidden />} data-testid="change-time">
          Change time
        </Button>
      )}
    >
      {(close) => (
        <div className="flex flex-col">
          <p className="px-2.5 pt-1.5 pb-1 text-caption font-medium text-muted">Other free times</p>
          <div className="max-h-72 overflow-y-auto scroll-quiet">
            {options.length === 0 && !loading && <p className="px-2.5 py-2 text-sm text-muted">No other free times nearby.</p>}
            {options.map((o) => {
              const p = slotParts(o.starts_at, o.ends_at, s.timezone);
              const sel = current === o.id;
              return (
                <button
                  key={o.id}
                  type="button"
                  onClick={() => {
                    onPick(o.id === s.slot_id ? null : o);
                    close();
                  }}
                  aria-pressed={sel}
                  className={cx("flex w-full items-center gap-3 rounded-lg px-2.5 py-2 text-left hover:bg-sunken", sel && "bg-sunken")}
                  data-testid="alt-slot"
                >
                  <span className="min-w-0 flex-1">
                    <span className="block text-sm font-medium text-ink">
                      {p.day} <span className="nums font-normal text-ink-2">· {p.time}</span>
                    </span>
                    <span className="block truncate text-caption text-muted">{personName(o.clinician)}</span>
                  </span>
                  {sel && <Check aria-hidden className="size-4 text-accent" />}
                </button>
              );
            })}
          </div>
          {more === null && (
            <button
              type="button"
              className="mt-1 flex items-center gap-2 rounded-lg px-2.5 py-2 text-left text-sm font-medium text-ink-2 hover:bg-sunken"
              onClick={() => {
                setLoading(true);
                void api
                  .availability(s.conversation_id)
                  .then(setMore)
                  .catch(() => setMore([]))
                  .finally(() => setLoading(false));
              }}
            >
              <Sparkles aria-hidden className="size-4 text-muted" />
              {loading ? "Loading…" : "Show all free times"}
            </button>
          )}
        </div>
      )}
    </Popover>
  );
}
