// Display helpers. Times are always shown in an explicit timezone with its name.

export const DEFAULT_TZ = "Asia/Singapore";

export function isZh(lang: string | null | undefined) {
  return lang === "zh";
}

export function clinicTextLanguage(language: string) {
  return language === "zh" || language === "ms" ? language : "en";
}

function locale(lang: string) {
  return isZh(lang) ? "zh-CN" : "en-SG";
}

export function formatDateTime(iso: string, tz: string = DEFAULT_TZ, lang = "en") {
  const d = new Date(iso);
  const date = new Intl.DateTimeFormat(locale(lang), {
    timeZone: tz,
    weekday: "short",
    day: "numeric",
    month: "short",
    year: "numeric",
  }).format(d);
  const time = new Intl.DateTimeFormat(locale(lang), { timeZone: tz, hour: "numeric", minute: "2-digit" }).format(d);
  return { date, time, tzLabel: tzLabel(tz, d) };
}

export function tzLabel(tz: string, d = new Date()) {
  try {
    const parts = new Intl.DateTimeFormat("en-SG", { timeZone: tz, timeZoneName: "shortOffset" }).formatToParts(d);
    const off = parts.find((p) => p.type === "timeZoneName")?.value ?? "";
    return `${tz.replace(/_/g, " ")} (${off})`;
  } catch {
    return tz;
  }
}

export function formatWhen(iso: string, tz: string = DEFAULT_TZ, lang = "en") {
  const f = formatDateTime(iso, tz, lang);
  return `${f.date}, ${f.time}`;
}

export function formatClock(iso: string, tz?: string) {
  return new Intl.DateTimeFormat("en-SG", {
    hour: "numeric",
    minute: "2-digit",
    ...(tz ? { timeZone: tz } : {}),
  }).format(new Date(iso));
}

export function relativeTime(iso: string | null | undefined) {
  if (!iso) return "";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Intl.DateTimeFormat("en-SG", { day: "numeric", month: "short" }).format(new Date(iso));
}

export function languageName(code: string) {
  return (
    { en: "English", ms: "Malay", zh: "Mandarin" } as Record<string, string>
  )[code] ?? code;
}

/** Patient-facing explanation of why a call did not connect. Never implies anyone answered. */
export function unansweredCopy(status: string, reason: string | null | undefined, zh: boolean) {
  const r = reason ?? status;
  if (r === "staff_offline" || r === "patient_offline")
    return zh
      ? { title: "护士目前不在线", body: "现在没有人可以接听。您可以留言，或请求护士回电。" }
      : { title: "Your nurse is offline right now", body: "Nobody is available to answer. You can leave a message or ask for a call back." };
  if (r === "staff_busy" || r === "patient_busy")
    return zh
      ? { title: "护士正在通话中", body: "护士正在接听另一通电话。您可以留言，或请求护士回电。" }
      : { title: "Your nurse is on another call", body: "They could not answer this call. You can leave a message or ask for a call back." };
  if (status === "declined" || r === "declined")
    return zh
      ? { title: "护士现在无法接听", body: "护士拒绝了这次来电。您可以留言，或请求护士回电。" }
      : { title: "Your nurse couldn't take the call", body: "The call was declined. You can leave a message or ask for a call back." };
  if (status === "missed" || r === "no_answer")
    return zh
      ? { title: "护士没有接听", body: "这次来电无人接听。您可以留言，或请求护士回电。" }
      : { title: "No answer", body: "Your nurse did not answer in time. You can leave a message or ask for a call back." };
  if (status === "failed")
    return zh
      ? { title: "通话未能接通", body: "连接出现问题。您可以再试一次、留言，或请求回电。" }
      : { title: "The call could not connect", body: "Something went wrong with the connection. You can try again, leave a message or ask for a call back." };
  return zh
    ? { title: "通话已结束", body: "" }
    : { title: "Call ended", body: "" };
}

export function endReasonLabel(reason: string | null | undefined) {
  if (!reason) return "";
  return (
    {
      staff_offline: "nurse offline",
      staff_busy: "nurse busy",
      patient_offline: "patient offline",
      patient_busy: "patient busy",
      no_answer: "no answer",
      declined: "declined",
      caller_cancelled: "cancelled by caller",
      ended_by_patient: "ended by patient",
      ended_by_nurse: "ended by nurse",
      ended_by_doctor: "ended by doctor",
      media_never_connected: "audio never connected",
      participant_left: "participant left",
      max_length: "maximum length reached",
    } as Record<string, string>
  )[reason] ?? reason.replace(/_/g, " ");
}

export function initials(name: string) {
  return name
    .replace(/\(.*?\)/g, "")
    .trim()
    .split(/\s+/)
    .slice(-2)
    .map((w) => w[0])
    .join("")
    .toUpperCase();
}

/** Compact date+time for small chips, e.g. "Tue 1 Dec, 10:00 am" / "12月1日 周二 上午10:00". */
export function formatShort(iso: string, tz: string = DEFAULT_TZ, lang = "en") {
  return new Intl.DateTimeFormat(isZh(lang) ? "zh-CN" : "en-SG", {
    timeZone: tz,
    weekday: "short",
    day: "numeric",
    month: isZh(lang) ? "numeric" : "short",
    hour: "numeric",
    minute: "2-digit",
  }).format(new Date(iso));
}

// ---------------------------------------------------------------------------------------------- nurse app (revamp)

/** Display name for a person (null-safe). */
export function personName(name: string | null | undefined) {
  return (name ?? "").trim();
}

/** First name-ish short form used in status lines, e.g. "Mdm Lin" stays, "Nurse Aisha" → "Aisha". */
export function shortName(name: string | null | undefined) {
  const n = personName(name);
  return n.replace(/^(Nurse|Dr|Doctor)\s+/i, "");
}

/** Slot as two lines: "Thu 3 Dec" and "3:00 – 3:30 pm". Always in the given timezone. */
export function slotParts(startsIso: string, endsIso: string | null | undefined, tz: string = DEFAULT_TZ) {
  const start = new Date(startsIso);
  const finish = endsIso ? new Date(endsIso) : null;
  const dates = new Intl.DateTimeFormat("en-SG", { timeZone: tz, weekday: "short", day: "numeric", month: "short" });
  const day = dates.format(start);
  const offsetChanges = finish && tzLabel(tz, start) !== tzLabel(tz, finish);
  const times = new Intl.DateTimeFormat("en-SG", {
    timeZone: tz, hour: "numeric", minute: "2-digit", timeZoneName: offsetChanges ? "shortOffset" : undefined,
  });
  let time = times.format(start);
  if (finish) {
    const endDay = dates.format(finish);
    time = day === endDay && !offsetChanges
      ? times.formatRange(start, finish)
      : `${time} – ${day === endDay ? "" : `${endDay}, `}${times.format(finish)}`;
  }
  return { day, time, weekday: new Intl.DateTimeFormat("en-SG", { timeZone: tz, weekday: "long" }).format(start) };
}

/** "just now", "20 s ago", "4 min ago", "2 h ago", "3 Dec". `now` lets callers tick. */
export function agoShort(iso: string | null | undefined, now = Date.now()) {
  if (!iso) return "";
  const s = Math.max(0, (now - new Date(iso).getTime()) / 1000);
  if (s < 10) return "just now";
  if (s < 60) return `${Math.floor(s / 10) * 10} s ago`;
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Intl.DateTimeFormat("en-SG", { day: "numeric", month: "short" }).format(new Date(iso));
}

/** Inbox timestamp: time today, weekday this week, else date. */
export function inboxTime(iso: string | null | undefined) {
  if (!iso) return "";
  const d = new Date(iso);
  const now = new Date();
  const days = (now.getTime() - d.getTime()) / 86_400_000;
  if (d.toDateString() === now.toDateString()) return new Intl.DateTimeFormat("en-SG", { hour: "numeric", minute: "2-digit" }).format(d);
  if (days < 6) return new Intl.DateTimeFormat("en-SG", { weekday: "short" }).format(d);
  return new Intl.DateTimeFormat("en-SG", { day: "numeric", month: "short" }).format(d);
}

export function toolVerb(tool: "book" | "reschedule" | "cancel") {
  return tool === "book" ? "New appointment" : tool === "reschedule" ? "Reschedule" : "Cancel appointment";
}

/** Fixed glossary for appointment kinds shown to Chinese readers (mirrors the API's kind_zh; never model output). */
const KIND_ZH: Record<string, string> = {
  "follow-up review": "复诊",
  "medication review": "药物复查",
  "blood pressure review": "血压复查",
  consultation: "门诊",
};
export function appointmentKind(kind: string, zh: boolean): string {
  return zh ? (KIND_ZH[kind.trim().toLowerCase()] ?? kind) : kind;
}
