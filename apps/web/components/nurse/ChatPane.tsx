"use client";
// The conversation timeline (chat, call events, Kiro offers and booking results) and the composer.
import { ArrowUp, BellRing, CalendarCheck2, CalendarClock, Check, Phone, PhoneMissed, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { Draft, Message, Offer } from "@kiro/contracts";
import { api, ApiError, newId } from "@/lib/api";
import { formatClock, languageName, personName, slotParts } from "@/lib/format";
import { type ConvState, offerFor } from "@/lib/store";
import { useStickyScroll } from "../Captions";
import { KiroAvatar, KiroByline } from "../brand/KiroAvatar";
import { Button, EmptyState, TranslatedToggle, cx } from "../ui";
import { Marked } from "./Marked";

function dayLabel(iso: string) {
  const d = new Date(iso);
  const now = new Date();
  const y = new Date(now);
  y.setDate(now.getDate() - 1);
  if (d.toDateString() === now.toDateString()) return "Today";
  if (d.toDateString() === y.toDateString()) return "Yesterday";
  return d.toLocaleDateString("en-SG", { weekday: "long", day: "numeric", month: "short" });
}

const OFFER_STATUS: Record<Offer["status"], { label: string; tone: string }> = {
  offered: { label: "Waiting for reply", tone: "bg-sunken text-ink-2" },
  accepted: { label: "Accepted · booking", tone: "bg-accent-soft text-accent-ink" },
  booked: { label: "Accepted · booked", tone: "bg-success-soft text-success" },
  declined: { label: "Declined", tone: "bg-sunken text-ink-2" },
  failed: { label: "Couldn't book", tone: "bg-warn-soft text-warn" },
  withdrawn: { label: "Withdrawn", tone: "bg-sunken text-muted" },
  expired: { label: "Expired", tone: "bg-sunken text-muted" },
};

function OfferBubble({ m, offer }: { m: Message; offer: Offer | null }) {
  const st = offer ? OFFER_STATUS[offer.status] : null;
  const p = offer?.starts_at ? slotParts(offer.starts_at, offer.ends_at, offer.timezone) : null;
  const [orig, setOrig] = useState(false);
  const english = m.approved_counterpart_text;
  return (
    <li className="flex justify-end" data-msg-id={m.id} data-testid="offer-message" data-status={offer?.status}>
      <div className="w-full max-w-[420px] overflow-hidden rounded-2xl rounded-br-md border border-line bg-surface shadow-card">
        <div className="flex items-center gap-2 border-b border-line px-4 py-2.5">
          <CalendarClock aria-hidden className="size-4 text-muted" />
          <p className="text-caption font-medium text-ink-2">Appointment offer</p>
          {st && <span className={cx("ml-auto rounded-full px-2 py-0.5 text-[12px] font-medium", st.tone)}>{st.label}</span>}
        </div>
        <div className="px-4 py-3">
          {p && offer?.tool !== "cancel" && (
            <p className="text-[15px] font-semibold text-ink">
              {p.day} <span className="nums font-medium text-ink-2">· {p.time}</span>
            </p>
          )}
          <p lang={orig || !english ? m.language : "en"} className="mt-1 text-sm leading-relaxed text-ink-2">
            {orig || !english ? m.text : english}
          </p>
          <div className="mt-2 flex items-center gap-2 text-[12px] text-muted">
            <span>Sent by {m.sender?.id ? personName(m.sender.display_name) : "you"}</span>
            <span aria-hidden className="text-faint">
              ·
            </span>
            <span>{formatClock(m.created_at)}</span>
            {english && (
              <TranslatedToggle
                className="ml-auto"
                showingOriginal={orig}
                onToggle={() => setOrig((x) => !x)}
                labels={{ translated: "English", original: languageName(m.language), showOriginal: `Show ${languageName(m.language)}`, showTranslation: "Show English" }}
              />
            )}
          </div>
        </div>
      </div>
    </li>
  );
}

function SystemLine({ m, icon, children }: { m: Message; icon: React.ReactNode; children: React.ReactNode }) {
  return (
    <li className="flex justify-center py-1" data-msg-id={m.id}>
      <span className="inline-flex max-w-full items-center gap-2 rounded-full border border-line bg-surface px-3.5 py-1.5 text-caption text-ink-2 shadow-card">
        <span aria-hidden className="shrink-0 text-muted [&_svg]:size-3.5">
          {icon}
        </span>
        <span className="truncate">{children}</span>
        <span className="shrink-0 text-muted">{formatClock(m.created_at)}</span>
      </span>
    </li>
  );
}

export function StaffMessage({ m, myId, c }: { m: Message; myId: string; c: ConvState }) {
  const card = (m.card ?? null) as Record<string, unknown> | null;
  const [orig, setOrig] = useState(false);
  const time = formatClock(m.created_at);

  if (m.origin === "call_event") {
    const missed = card?.status === "missed" || card?.status === "declined";
    return (
      <SystemLine m={m} icon={missed ? <PhoneMissed className={missed ? "text-danger" : ""} /> : <Phone />}>
        {m.text}
      </SystemLine>
    );
  }
  if (m.origin === "offer") return <OfferBubble m={m} offer={offerFor(c, m)} />;
  if (m.origin === "action_result" && card?.type === "appointment") {
    const when = typeof card.starts_at === "string" ? slotParts(card.starts_at, (card.ends_at as string) ?? null, String(card.timezone ?? "Asia/Singapore")) : null;
    const status = String(card.status ?? "");
    return (
      <SystemLine m={m} icon={<CalendarCheck2 className="text-success" />}>
        <span className="font-medium text-ink">{status === "cancelled" ? "Cancelled" : status === "rescheduled" ? "Rescheduled" : "Booked"}</span>
        {when && status !== "cancelled" && (
          <>
            {" "}
            · {when.day}, {when.time}
          </>
        )}
      </SystemLine>
    );
  }
  if (m.origin === "reminder") {
    return (
      <SystemLine m={m} icon={<BellRing />}>
        Reminder sent{m.approved_counterpart_text ? ` · ${m.approved_counterpart_text}` : ""}
      </SystemLine>
    );
  }

  const fromPatient = m.sender_role === "patient";
  const mine = m.sender?.id === myId;
  const response = card?.type === "offer_response" ? String(card.response ?? "") : null;

  // What the nurse reads: English. Patient text → machine translation (original one tap away).
  // Approved messages → the reviewed English counterpart (the sent patient-language text one tap away).
  const approved = m.origin === "approved_reply" || m.origin === "approved_summary" || m.origin === "action_result";
  const tr = m.translation;
  let primary = m.text;
  let primaryLang = m.language;
  let alt: { text: string; lang: string; kind: "translated" | "sent" } | null = null;
  let translating = false;
  if (fromPatient && m.language !== "en") {
    if (tr?.text) {
      primary = tr.text;
      primaryLang = "en";
      alt = { text: m.text, lang: m.language, kind: "translated" };
    } else translating = !response && (!tr || tr.status === "pending");
  } else if (approved && m.approved_counterpart_text && m.language !== "en") {
    primary = m.approved_counterpart_text;
    primaryLang = m.approved_counterpart_language ?? "en";
    alt = { text: m.text, lang: m.language, kind: "sent" };
  }
  const showAlt = orig && alt ? alt : null;

  return (
    <li className={cx("group flex", fromPatient ? "justify-start" : "justify-end")} data-msg-id={m.id} data-testid={approved ? "staff-approved-message" : "staff-message"}>
      <div className={cx("flex max-w-[min(560px,85%)] flex-col", fromPatient ? "items-start" : "items-end")}>
        <div
          className={cx(
            "rounded-2xl px-4 py-2.5",
            fromPatient ? "rounded-bl-md border border-line bg-surface shadow-card" : "rounded-br-md bg-sunken",
          )}
        >
          {response && (
            <p className={cx("mb-1 inline-flex items-center gap-1 text-[12px] font-medium", response === "accept" ? "text-success" : "text-muted")}>
              {response === "accept" ? <Check aria-hidden className="size-3.5" /> : <X aria-hidden className="size-3.5" />}
              {response === "accept" ? "Accepted the offer" : "Declined the offer"}
            </p>
          )}
          <p lang={showAlt ? showAlt.lang : primaryLang} className="text-[15px] leading-relaxed whitespace-pre-wrap text-ink">
            {showAlt ? showAlt.text : <Marked text={primary} spans={tr?.clarification_needed && primaryLang === "en" ? tr.uncertain_spans : null} />}
          </p>
          {translating && <p className="anim-pulse mt-1 text-[12px] text-muted">Translating…</p>}
          {fromPatient && tr?.status === "unavailable" && <p className="mt-1 text-[12px] text-muted">Original message · translation unavailable</p>}
        </div>
        <div className={cx("mt-1 flex items-center gap-1.5 px-1 text-[12px] text-muted", !fromPatient && "flex-row-reverse")} data-testid={alt?.kind === "translated" ? "message-translation" : undefined}>
          <span>{time}</span>
          {!fromPatient && !mine && m.sender && (
            <>
              <span aria-hidden className="text-faint">
                ·
              </span>
              <span>{personName(m.sender.display_name)}</span>
            </>
          )}
          {alt && (
            <>
              <span aria-hidden className="text-faint">
                ·
              </span>
              <TranslatedToggle
                showingOriginal={orig}
                onToggle={() => setOrig((x) => !x)}
                labels={
                  alt.kind === "translated"
                    ? { translated: "Translated", original: languageName(alt.lang), showOriginal: "Show original", showTranslation: "Show translation" }
                    : { translated: `Sent in ${languageName(alt.lang)}`, original: languageName(alt.lang), showOriginal: "Show", showTranslation: "Show English" }
                }
              />
            </>
          )}
        </div>
      </div>
    </li>
  );
}

export function Timeline({ messages, myId, c, patientName, header }: { messages: Message[]; myId: string; c: ConvState; patientName: string; header?: React.ReactNode }) {
  const ref = useStickyScroll<HTMLDivElement>(`${messages.length}:${c.tick}`);
  let lastDay = "";
  return (
    <div ref={ref} className="scroll-quiet min-h-0 flex-1 overflow-y-auto px-4 py-6 sm:px-6" data-testid="staff-chat">
      {header}
      {messages.length === 0 ? (
        <EmptyState size="sm" title={`No messages with ${patientName} yet`}>
          Write below, or call. Kiro will keep notes as you talk.
        </EmptyState>
      ) : (
        <ol className="mx-auto flex max-w-[760px] flex-col gap-3">
          {messages.map((m) => {
            const day = dayLabel(m.created_at);
            const sep = day !== lastDay;
            lastDay = day;
            return (
              <FragmentWithSep key={m.id} sep={sep ? day : null}>
                <StaffMessage m={m} myId={myId} c={c} />
              </FragmentWithSep>
            );
          })}
        </ol>
      )}
    </div>
  );
}

function FragmentWithSep({ sep, children }: { sep: string | null; children: React.ReactNode }) {
  return (
    <>
      {sep && (
        <li aria-hidden className="flex items-center gap-3 py-2 text-[12px] font-medium text-muted">
          <span className="h-px flex-1 bg-line" />
          {sep}
          <span className="h-px flex-1 bg-line" />
        </li>
      )}
      {children}
    </>
  );
}

// ---------------------------------------------------------------------------------------------- reply suggestion

/** The newest reply draft that still needs the nurse (or is being written). */
export function openReplyDraft(c: ConvState): Draft | null {
  const xs = Object.values(c.drafts)
    .filter((d) => d.kind === "reply" && (d.status === "generating" || d.status === "needs_review" || d.status === "failed" || d.status === "stale"))
    .sort((a, b) => b.created_at.localeCompare(a.created_at));
  return xs[0] ?? null;
}

function ReplySuggestion({ draft, onDraft, patientLanguage }: { draft: Draft; onDraft: (d: Draft) => void; patientLanguage: string }) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(draft.staff_text);
  const [showPatient, setShowPatient] = useState(false);
  const [busy, setBusy] = useState<null | "send" | "save" | "discard">(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    if (!editing) setText(draft.staff_text);
  }, [draft.staff_text, editing]);

  const fail = (e: unknown) =>
    setErr(e instanceof ApiError && e.status === 409 ? "This reply changed. Check it and try again." : e instanceof Error ? e.message : "Something went wrong.");

  async function discard() {
    setBusy("discard");
    try {
      onDraft(await api.rejectDraft(draft.id, draft.revision, "Not used"));
    } catch (e) {
      fail(e);
    } finally {
      setBusy(null);
    }
  }
  async function save() {
    setBusy("save");
    setErr(null);
    try {
      onDraft(await api.editDraft(draft.id, { expected_revision: draft.revision, staff_text: text, retranslate: true }));
      setEditing(false);
    } catch (e) {
      fail(e);
    } finally {
      setBusy(null);
    }
  }
  async function send() {
    setBusy("send");
    setErr(null);
    try {
      // Approve exactly the revision + content hash on screen.
      const r = await api.approveDraft(draft.id, draft.revision, draft.content_hash, newId());
      onDraft(r.draft);
    } catch (e) {
      fail(e);
      void api.draft(draft.id).then(onDraft).catch(() => {});
    } finally {
      setBusy(null);
    }
  }

  if (draft.status === "generating")
    return (
      <div className="anim-in mb-2 flex items-center gap-2.5 rounded-xl border border-line bg-surface px-3.5 py-2.5 shadow-card" data-testid="reply-suggestion" data-status="generating">
        <KiroAvatar size={20} state="thinking" />
        <p className="text-sm text-muted">Kiro is writing a reply…</p>
      </div>
    );
  if (draft.status === "failed" || draft.status === "stale")
    return (
      <div className="anim-in mb-2 flex items-center gap-2.5 rounded-xl border border-line bg-surface px-3.5 py-2.5" data-testid="reply-suggestion" data-status={draft.status}>
        <KiroAvatar size={20} />
        <p className="flex-1 text-sm text-muted">{draft.status === "stale" ? "The conversation moved on, so this reply is out of date." : "Kiro couldn't write a reply this time."}</p>
        <Button size="xs" variant="ghost" loading={busy === "discard"} onClick={() => void discard()}>
          Dismiss
        </Button>
      </div>
    );

  const sameLang = draft.patient_language === draft.staff_language;
  return (
    <div className="anim-in mb-2 rounded-xl border border-line bg-surface shadow-raised" data-testid="reply-suggestion" data-status={draft.status}>
      <div className="flex items-center gap-2 px-4 pt-3">
        <KiroByline note="Suggested reply" />
        <button type="button" aria-label="Dismiss suggested reply" onClick={() => void discard()} className="ml-auto rounded-full p-1 text-muted hover:bg-sunken hover:text-ink">
          <X aria-hidden className="size-4" />
        </button>
      </div>
      <div className="px-4 pt-2 pb-3">
        {editing ? (
          <textarea
            aria-label="Edit suggested reply"
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={3}
            autoFocus
            className="w-full resize-none rounded-md border border-line-strong bg-surface px-3 py-2 text-[15px] leading-relaxed text-ink focus:border-accent focus:outline-none"
            data-testid="reply-edit"
          />
        ) : (
          <p lang={showPatient ? draft.patient_language : draft.staff_language} className="text-[15px] leading-relaxed whitespace-pre-wrap text-ink" data-testid="reply-text">
            {showPatient ? draft.patient_text : draft.staff_text}
          </p>
        )}
        <div className="mt-3 flex flex-wrap items-center gap-1.5">
          {editing ? (
            <>
              <Button size="sm" variant="primary" loading={busy === "save"} disabled={!text.trim() || !!busy} onClick={() => void save()}>
                Save
              </Button>
              <Button size="sm" variant="ghost" disabled={!!busy} onClick={() => setEditing(false)}>
                Cancel
              </Button>
            </>
          ) : (
            <>
              <Button size="sm" variant="primary" icon={<ArrowUp aria-hidden />} loading={busy === "send"} disabled={!!busy} onClick={() => void send()} data-testid="reply-send">
                Send
              </Button>
              <Button size="sm" variant="ghost" disabled={!!busy} onClick={() => setEditing(true)}>
                Edit
              </Button>
              {!sameLang && (
                <TranslatedToggle
                  className="ml-auto"
                  showingOriginal={showPatient}
                  onToggle={() => setShowPatient((x) => !x)}
                  labels={{
                    translated: `Sends in ${languageName(patientLanguage)}`,
                    original: languageName(patientLanguage),
                    showOriginal: "Preview",
                    showTranslation: "Show English",
                  }}
                />
              )}
            </>
          )}
        </div>
        {err && (
          <p className="mt-2 text-caption text-danger" role="alert">
            {err}
          </p>
        )}
      </div>
    </div>
  );
}

export function StaffComposer({
  convId,
  patientName,
  patientLanguage,
  draft,
  canSuggest,
  onDraft,
  onSent,
}: {
  convId: string;
  patientName: string;
  patientLanguage: string;
  draft: Draft | null;
  /** a patient message exists to reply to */
  canSuggest: boolean;
  onDraft: (d: Draft) => void;
  onSent: (m: Message) => void;
}) {
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [asking, setAsking] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const key = useRef<string | null>(null);
  const area = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    const el = area.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
  }, [text]);
  useEffect(() => {
    setText("");
    setErr(null);
  }, [convId]);

  async function send() {
    const body = text.trim();
    if (!body || sending) return;
    setSending(true);
    setErr(null);
    key.current ??= newId();
    try {
      onSent(await api.sendMessage(convId, body, null, key.current));
      setText("");
      key.current = null;
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Not sent");
    } finally {
      setSending(false);
    }
  }
  async function suggest() {
    setAsking(true);
    setErr(null);
    try {
      onDraft(await api.createDraft(convId, null));
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Kiro couldn't start a reply.");
    } finally {
      setAsking(false);
    }
  }

  return (
    <div className="bg-surface px-4 pt-2 pb-4 sm:px-6">
      <div className="mx-auto max-w-[760px]">
        {draft && <ReplySuggestion key={draft.id} draft={draft} onDraft={onDraft} patientLanguage={patientLanguage} />}
        {err && (
          <p className="mb-2 text-caption text-danger" role="alert">
            Couldn&apos;t send: {err}
          </p>
        )}
        <form
          className="flex items-end gap-2 rounded-2xl border border-line-strong bg-surface p-1.5 pl-4 shadow-card transition-[border-color,box-shadow] focus-within:border-ink/30 focus-within:shadow-raised"
          onSubmit={(e) => {
            e.preventDefault();
            void send();
          }}
        >
          <label htmlFor="staff-composer" className="sr-only">
            Message to {patientName}
          </label>
          <textarea
            id="staff-composer"
            ref={area}
            rows={1}
            value={text}
            data-testid="staff-composer"
            onChange={(e) => {
              setText(e.target.value);
              key.current = null;
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                void send();
              }
            }}
            placeholder={`Message ${patientName}`}
            className="max-h-40 min-h-9 flex-1 resize-none bg-transparent py-2 text-[15px] leading-snug text-ink placeholder:text-muted focus:outline-none"
          />
          {canSuggest && !draft && !text && (
            <button
              type="button"
              onClick={() => void suggest()}
              disabled={asking}
              className="mb-0.5 inline-flex h-8 shrink-0 items-center gap-1.5 rounded-full px-2.5 text-caption font-medium text-ink-2 hover:bg-sunken disabled:opacity-50"
              data-testid="suggest-reply"
            >
              <KiroAvatar size={16} state={asking ? "thinking" : "idle"} />
              Suggest reply
            </button>
          )}
          <button
            type="submit"
            disabled={!text.trim() || sending}
            aria-label="Send message"
            data-testid="staff-send"
            className="inline-flex size-9 shrink-0 items-center justify-center rounded-full bg-ink text-bg transition-opacity hover:bg-ink/85 disabled:opacity-25"
          >
            <ArrowUp aria-hidden className="size-[18px]" />
          </button>
        </form>
      </div>
    </div>
  );
}
