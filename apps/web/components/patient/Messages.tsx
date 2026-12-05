"use client";
// Patient chat items: plain bubbles, clinic messages, appointment offers and confirmations, call events.
// Provenance stays quiet: translated text shows the patient's language with "Translated · Show original".
import {
  BellRing,
  CalendarCheck2,
  CalendarClock,
  CalendarX2,
  Check,
  Clock,
  FileText,
  Loader2,
  MapPin,
  Phone,
  PhoneMissed,
  Square,
  Stethoscope,
  Volume2,
} from "lucide-react";
import { useRef, useState } from "react";
import type { Message, Offer } from "@kiro/contracts";
import { api, ApiError, newId } from "@/lib/api";
import { DEFAULT_TZ, appointmentKind, formatClock, isZh } from "@/lib/format";
import { Button, TranslatedToggle, cx } from "../ui";

type T = (en: string, zh: string) => string;
const tr = (zh: boolean): T => (en, cn) => (zh ? cn : en);

const CLINIC = new Set(["approved_reply", "approved_summary", "action_result", "reminder"]);

// ------------------------------------------------------------------------------------------------ date helpers

function locale(zh: boolean) {
  return zh ? "zh-CN" : "en-SG";
}

/** Big, plain date parts for cards: "Thursday", "3 December", "3:00 pm". */
export function dateParts(iso: string, tz: string, zh: boolean) {
  const d = new Date(iso);
  const f = (o: Intl.DateTimeFormatOptions) => new Intl.DateTimeFormat(locale(zh), { timeZone: tz, ...o }).format(d);
  return {
    weekday: f({ weekday: "long" }),
    weekdayShort: f({ weekday: "short" }),
    dateShort: zh ? f({ month: "long", day: "numeric" }) : f({ day: "numeric", month: "short" }),
    date: zh ? f({ month: "long", day: "numeric" }) : f({ day: "numeric", month: "long" }),
    time: f({ hour: "numeric", minute: "2-digit", hour12: true }),
    short: zh
      ? f({ month: "numeric", day: "numeric", weekday: "short", hour: "numeric", minute: "2-digit", hour12: true })
      : f({ weekday: "short", day: "numeric", month: "short", hour: "numeric", minute: "2-digit", hour12: true }),
  };
}

/** "Today" / "Yesterday" / "Thu 3 Dec" separators for the chat. */
export function dayLabel(iso: string, zh: boolean, tz = DEFAULT_TZ) {
  const key = (d: Date) => new Intl.DateTimeFormat("en-CA", { timeZone: tz }).format(d);
  const d = new Date(iso);
  const today = key(new Date());
  const yest = key(new Date(Date.now() - 86_400_000));
  if (key(d) === today) return zh ? "今天" : "Today";
  if (key(d) === yest) return zh ? "昨天" : "Yesterday";
  return new Intl.DateTimeFormat(locale(zh), {
    timeZone: tz,
    weekday: "short",
    day: "numeric",
    month: zh ? "numeric" : "short",
  }).format(d);
}

// ------------------------------------------------------------------------------------------------ read aloud

function ReadAloud({ message, zh }: { message: Message; zh: boolean }) {
  const [state, setState] = useState<"idle" | "loading" | "playing" | "error">("idle");
  const audio = useRef<HTMLAudioElement | null>(null);
  const t = tr(zh);
  async function play() {
    if (state === "playing") {
      audio.current?.pause();
      setState("idle");
      return;
    }
    setState("loading");
    try {
      const blob = await api.speech(message.id);
      const url = URL.createObjectURL(blob);
      const a = new Audio(url);
      audio.current = a;
      a.onended = () => {
        setState("idle");
        URL.revokeObjectURL(url);
      };
      await a.play();
      setState("playing");
    } catch (e) {
      setState("error");
      if (!(e instanceof ApiError)) console.warn("read-aloud failed");
    }
  }
  return (
    <span className="inline-flex items-center gap-2">
      <button
        type="button"
        onClick={() => void play()}
        data-testid="read-aloud"
        aria-pressed={state === "playing"}
        className="-ml-2 inline-flex min-h-11 items-center gap-1.5 rounded-full px-2.5 text-[15px] font-medium text-ink-2 hover:bg-sunken hover:text-ink"
      >
        {state === "loading" ? (
          <Loader2 aria-hidden className="size-[18px] animate-spin" />
        ) : state === "playing" ? (
          <Square aria-hidden className="size-4" />
        ) : (
          <Volume2 aria-hidden className="size-[18px]" />
        )}
        {state === "playing" ? t("Stop", "停止") : t("Listen", "朗读")}
      </button>
      {state === "error" && <span className="text-[14px] text-danger">{t("Can't play right now", "暂时无法朗读")}</span>}
    </span>
  );
}

// ------------------------------------------------------------------------------------------------ cards

function Detail({ icon, children }: { icon: React.ReactNode; children: React.ReactNode }) {
  return (
    <p className="flex items-start gap-2.5 text-[17px] leading-snug text-ink-2">
      <span aria-hidden className="mt-0.5 shrink-0 text-muted [&_svg]:size-[18px]">
        {icon}
      </span>
      <span className="min-w-0">{children}</span>
    </p>
  );
}

function BigWhen({ iso, tz, zh, struck }: { iso: string; tz: string; zh: boolean; struck?: boolean }) {
  const p = dateParts(iso, tz, zh);
  return (
    <div className={cx(struck && "text-muted line-through decoration-1")}>
      <p className="text-[15px] font-medium text-muted">{p.weekday}</p>
      <p className="text-[26px] font-semibold leading-tight tracking-tight text-ink nums">
        {p.date}
        <span className="text-ink-2"> · </span>
        {p.time}
      </p>
    </div>
  );
}

/** Confirmed / cancelled appointment (from a booking confirmation message). */
function AppointmentCard({ card, zh }: { card: Record<string, unknown>; zh: boolean }) {
  const t = tr(zh);
  const status = String(card.status ?? "");
  const tz = String(card.timezone ?? DEFAULT_TZ);
  const cancelled = status === "cancelled";
  return (
    <div className="mt-3 rounded-xl border border-line bg-bg p-4" data-testid="appointment-card" data-status={status}>
      <p className={cx("inline-flex items-center gap-1.5 text-[15px] font-semibold", cancelled ? "text-ink-2" : "text-success")}>
        {cancelled ? <CalendarX2 aria-hidden className="size-[18px]" /> : <CalendarCheck2 aria-hidden className="size-[18px]" />}
        {cancelled ? t("Cancelled", "已取消") : t("Confirmed", "已确认")}
      </p>
      {typeof card.starts_at === "string" && (
        <div className="mt-2">
          <BigWhen iso={card.starts_at} tz={tz} zh={zh} struck={cancelled} />
        </div>
      )}
      <div className="mt-3 flex flex-col gap-1.5">
        {typeof card.kind === "string" && card.kind && <Detail icon={<CalendarClock />}>{appointmentKind(card.kind, zh)}</Detail>}
        {typeof card.clinician === "string" && card.clinician && <Detail icon={<Stethoscope />}>{card.clinician}</Detail>}
        {typeof card.location === "string" && card.location && <Detail icon={<MapPin />}>{card.location}</Detail>}
      </div>
    </div>
  );
}

const OFFER_TITLE: Record<Offer["tool"], [string, string]> = {
  reschedule: ["A new time for your appointment", "为您改约的新时间"],
  book: ["An appointment for you", "为您安排的预约"],
  cancel: ["Cancel your appointment?", "取消这次预约？"],
};

/** An appointment offer sent by the care team. The patient's Accept is the confirmation; nothing books before it. */
export function OfferCard({ offer, message, zh }: { offer: Offer; message: Message; zh: boolean }) {
  const t = tr(zh);
  const [busy, setBusy] = useState<null | "accept" | "decline">(null);
  const [err, setErr] = useState<string | null>(null);
  const [local, setLocal] = useState<Offer | null>(null);
  const keys = useRef<Record<string, string>>({});
  // The server's copy wins once it is at least as far along as ours.
  const o = local && rank(local.status) > rank(offer.status) ? local : offer;
  const tz = o.timezone || DEFAULT_TZ;
  const cancel = o.tool === "cancel";
  const [titleEn, titleZh] = OFFER_TITLE[o.tool];

  async function respond(r: "accept" | "decline") {
    setBusy(r);
    setErr(null);
    keys.current[r] ??= newId(); // reused if this exact tap is retried
    try {
      const res = await api.respondOffer(o.id, r, keys.current[r]);
      setLocal(res.offer);
    } catch (e) {
      if (e instanceof ApiError && e.code === "offer_expired") setErr(t("This time is too soon to change now. Please message your nurse.", "离预约时间太近了，请给护士发消息。"));
      else if (e instanceof ApiError && e.code === "offer_closed") setErr(null);
      else setErr(t("That didn't go through. Please try again.", "没有成功，请再试一次。"));
    } finally {
      setBusy(null);
    }
  }

  const when = o.starts_at ?? (cancel ? o.previous_starts_at : null);
  return (
    <li className="flex justify-start" data-testid="offer-message">
      <article
        className="w-full max-w-[min(100%,26rem)] rounded-2xl border border-line bg-surface p-4 shadow-card"
        data-testid="offer-card"
        data-status={o.status}
        data-tool={o.tool}
        aria-label={zh ? titleZh : titleEn}
      >
        <p className="inline-flex items-center gap-1.5 text-[15px] font-semibold text-ink-2">
          {cancel ? <CalendarX2 aria-hidden className="size-[18px]" /> : <CalendarClock aria-hidden className="size-[18px]" />}
          {zh ? titleZh : titleEn}
        </p>
        {when && (
          <div className="mt-2">
            <BigWhen iso={when} tz={tz} zh={zh} struck={cancel && o.status === "booked"} />
          </div>
        )}
        <div className="mt-3 flex flex-col gap-1.5">
          {o.previous_starts_at && !cancel && (
            <Detail icon={<Clock />}>
              {t("Instead of ", "原来是 ")}
              <span className="nums">{dateParts(o.previous_starts_at, tz, zh).short}</span>
            </Detail>
          )}
          {o.appointment_kind && <Detail icon={<CalendarClock />}>{appointmentKind(o.appointment_kind, zh)}</Detail>}
          {o.clinician && <Detail icon={<Stethoscope />}>{o.clinician}</Detail>}
          {o.location && <Detail icon={<MapPin />}>{o.location}</Detail>}
        </div>
        <p lang={message.language} className="mt-3 border-t border-line pt-3 text-[16px] leading-relaxed text-ink-2">
          {message.text}
        </p>

        <div className="mt-4" aria-live="polite">
          {o.status === "offered" ? (
            <div className="grid grid-cols-1 gap-2.5 min-[360px]:grid-cols-2">
              <Button
                size="xl"
                variant="primary"
                className="w-full px-4"
                loading={busy === "accept"}
                disabled={!!busy}
                onClick={() => void respond("accept")}
                icon={<Check aria-hidden />}
                data-testid="offer-accept"
              >
                {cancel ? t("Yes, cancel", "好的，取消") : t("Accept", "接受")}
              </Button>
              <Button
                size="xl"
                variant="secondary"
                className="w-full px-4"
                loading={busy === "decline"}
                disabled={!!busy}
                onClick={() => void respond("decline")}
                data-testid="offer-decline"
              >
                {cancel ? t("Keep it", "保留预约") : t("Not this time", "这次不用")}
              </Button>
            </div>
          ) : (
            <OfferStatus offer={o} zh={zh} />
          )}
          {err && (
            <p className="mt-2 text-[15px] text-danger" role="alert">
              {err}
            </p>
          )}
        </div>
      </article>
    </li>
  );
}

const RANK: Record<Offer["status"], number> = { offered: 0, accepted: 1, booked: 2, declined: 2, failed: 2, withdrawn: 2, expired: 2 };
const rank = (s: Offer["status"]) => RANK[s] ?? 0;

function OfferStatus({ offer, zh }: { offer: Offer; zh: boolean }) {
  const t = tr(zh);
  const cancel = offer.tool === "cancel";
  let tone: "ok" | "neutral" | "warn" = "neutral";
  let title = "";
  let body = "";
  switch (offer.status) {
    case "accepted":
      title = cancel ? t("Cancelling…", "正在取消…") : t("Confirming…", "正在确认…");
      break;
    case "booked":
      tone = "ok";
      if (cancel) {
        title = t("Cancelled", "已取消");
        body = t("Your appointment has been cancelled.", "您的预约已取消。");
      } else {
        title = t("Confirmed", "已确认");
        body = t("We'll remind you the day before.", "我们会在前一天提醒您。");
      }
      break;
    case "declined":
      title = cancel ? t("Kept as it is", "预约保持不变") : t("Not this time", "这次不用");
      body = t("Your care team knows. Message them any time.", "护理团队已经知道了。有需要随时发消息。");
      break;
    case "failed":
      tone = "warn";
      title = t("This time is no longer available", "这个时间已经没有了");
      body = t("Your care team will send another option.", "护理团队会再给您安排别的时间。");
      break;
    case "withdrawn":
      title = t("No longer offered", "此安排已撤回");
      body = t("Your care team will be in touch.", "护理团队会再联系您。");
      break;
    case "expired":
      title = t("This offer has passed", "此安排已过期");
      body = t("Message your nurse if you still need a change.", "如果还需要更改，请给护士发消息。");
      break;
  }
  return (
    <div
      className={cx(
        "flex items-start gap-3 rounded-xl px-4 py-3",
        tone === "ok" ? "bg-success-soft" : tone === "warn" ? "bg-warn-soft" : "bg-sunken",
      )}
      data-testid="offer-status"
      data-status={offer.status}
      role="status"
    >
      <span aria-hidden className={cx("mt-0.5", tone === "ok" ? "text-success" : tone === "warn" ? "text-warn" : "text-muted")}>
        {offer.status === "accepted" ? (
          <Loader2 className="size-5 animate-spin" />
        ) : tone === "ok" ? (
          cancel ? <CalendarX2 className="size-5" /> : <CalendarCheck2 className="size-5" />
        ) : (
          <CalendarClock className="size-5" />
        )}
      </span>
      <div>
        <p className="text-[17px] font-semibold text-ink">{title}</p>
        {body && <p className="text-[16px] text-ink-2">{body}</p>}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------------------------------------ bubbles

function Time({ iso, className }: { iso: string; className?: string }) {
  return <time dateTime={iso} className={cx("whitespace-nowrap text-[13px] nums", className)}>{formatClock(iso)}</time>;
}

const toggleLabels = (zh: boolean, otherLang: string | null | undefined) => ({
  translated: zh ? "已翻译" : "Translated",
  original: zh ? "原文" : "Original",
  showOriginal: zh ? (otherLang === "en" ? "显示英文原文" : "显示原文") : otherLang === "en" ? "Show English" : "Show original",
  showTranslation: zh ? "显示翻译" : "Show translation",
});

const toggleCls = "text-[14px] [&_button]:inline-flex [&_button]:min-h-11 [&_button]:items-center";

export function PatientMessage({ m, myId, zh, offer }: { m: Message; myId: string; zh: boolean; offer?: Offer | null }) {
  const t = tr(zh);
  const mine = m.sender?.id === myId;
  const card = (m.card ?? null) as Record<string, unknown> | null;
  const [showOriginal, setShowOriginal] = useState(false);

  if (m.origin === "offer" && (offer ?? m.offer)) return <OfferCard offer={(offer ?? m.offer)!} message={m} zh={zh} />;

  if (m.origin === "call_event") {
    const missed = card?.kind === "missed" || card?.status === "missed" || card?.status === "declined";
    return (
      <li className="flex justify-center py-1" data-testid="call-event">
        <span className="inline-flex items-center gap-2 rounded-full bg-sunken px-3.5 py-1.5 text-[15px] text-ink-2">
          {missed ? <PhoneMissed aria-hidden className="size-4" /> : <Phone aria-hidden className="size-4" />}
          {zh ? callEventZh(card) : m.text}
          <Time iso={m.created_at} className="text-muted" />
        </span>
      </li>
    );
  }

  if (CLINIC.has(m.origin)) {
    const kind = card?.type;
    const head =
      kind === "reminder"
        ? { icon: <BellRing aria-hidden className="size-4" />, label: t("Reminder", "提醒") }
        : kind === "summary"
          ? { icon: <FileText aria-hidden className="size-4" />, label: t("Call summary", "通话摘要") }
          : null;
    const hasOriginal = !!m.approved_counterpart_text && m.approved_counterpart_text !== m.text;
    const body = showOriginal && hasOriginal ? m.approved_counterpart_text! : m.text;
    const bodyLang = showOriginal && hasOriginal ? (m.approved_counterpart_language ?? "en") : m.language;
    return (
      <li className="flex justify-start" data-testid="approved-message" data-origin={m.origin}>
        <div className="max-w-[88%] rounded-[22px] rounded-bl-md border border-line bg-surface px-4 py-3 shadow-card">
          {head && (
            <p className="mb-1 inline-flex items-center gap-1.5 text-[14px] font-semibold text-ink-2">
              {head.icon}
              {head.label}
            </p>
          )}
          <p lang={bodyLang} className="whitespace-pre-wrap text-[18px] leading-relaxed text-ink">
            {body}
          </p>
          {kind === "appointment" && card && <AppointmentCard card={card} zh={zh} />}
          <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-0">
            {hasOriginal && (
              <TranslatedToggle
                className={toggleCls}
                showingOriginal={showOriginal}
                onToggle={() => setShowOriginal((v) => !v)}
                labels={toggleLabels(zh, m.approved_counterpart_language)}
              />
            )}
            {m.speech_available && <ReadAloud message={m} zh={zh} />}
          </div>
          <p className="mt-1 flex items-center justify-between gap-3 text-[13px] text-muted">
            <span data-testid="reviewed-by">
              {zh && <span lang="zh">已审核 · </span>}Reviewed by {m.reviewer_name ?? "your care team"}
            </span>
            <Time iso={m.created_at} />
          </p>
        </div>
      </li>
    );
  }

  // Human-authored. The other person's words arrive in my language when a translation exists.
  const translation = m.translation;
  const hasTr = !mine && !!translation?.text && translation.status === "ready" && translation.text !== m.text;
  const showTr = hasTr && !showOriginal;
  return (
    <li className={cx("flex", mine ? "justify-end" : "justify-start")} data-testid="message" data-mine={mine || undefined}>
      <div
        className={cx(
          "max-w-[82%] rounded-[22px] px-4 py-2.5",
          mine ? "rounded-br-md bg-ink text-bg" : "rounded-bl-md border border-line bg-surface text-ink shadow-card",
        )}
      >
        <p lang={showTr ? translation!.target_language : m.language} className="whitespace-pre-wrap text-[18px] leading-relaxed">
          {showTr ? translation!.text : m.text}
        </p>
        <div className={cx("mt-0.5 flex flex-wrap items-center gap-x-3", hasTr ? "justify-between" : "justify-end")}>
          {hasTr && (
            <TranslatedToggle
              className={toggleCls}
              showingOriginal={showOriginal}
              onToggle={() => setShowOriginal((v) => !v)}
              labels={toggleLabels(zh, m.language)}
            />
          )}
          <Time iso={m.created_at} className={mine ? "text-bg/70" : "text-muted"} />
        </div>
      </div>
    </li>
  );
}

function callEventZh(card: Record<string, unknown> | null) {
  const s = card?.status;
  if (s === "declined") return "通话被拒绝";
  if (s === "missed") return "未接来电";
  return "通话记录";
}

export { isZh };
