"use client";
import { type ReactNode, useEffect, useState } from "react";
import { CalendarDays, ChevronDown, ClipboardCheck, FileText, Heart, MessagesSquare } from "lucide-react";
import { Button, Notice, Spinner } from "../ui";
import { familyApi, type FamilyLink, type SharedCare as Shared, type UiText } from "@/lib/family";
import { checkinChoices } from "@/lib/checkinChoices";

function date(value: string, zh: boolean, zone?: string) {
  return new Intl.DateTimeFormat(zh ? "zh-SG" : "en-SG", {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: zone || "Asia/Singapore",
  }).format(new Date(value));
}

function CareSection({
  label,
  icon,
  entries,
  t,
}: {
  label: string;
  icon: ReactNode;
  entries: ReactNode[];
  t: UiText;
}) {
  if (!entries.length) return null;
  return (
    <section className="border-t border-line py-4 sm:py-5">
      <h3 className="flex items-center gap-2 text-sm font-semibold text-ink-2">
        <span aria-hidden className="shrink-0 text-muted [&_svg]:size-4">
          {icon}
        </span>
        {label}
      </h3>
      <ul className="mt-2.5">{entries[0]}</ul>
      {entries.length > 1 && (
        <details className="group/more mt-1">
          <summary className="inline-flex min-h-11 cursor-pointer list-none items-center gap-1.5 text-sm font-medium text-accent-ink">
            <span className="group-open/more:hidden">
              {t(`Show ${entries.length - 1} more`, `再查看 ${entries.length - 1} 项`)}
            </span>
            <span className="hidden group-open/more:inline">{t("Show less", "收起")}</span>
            <span className="sr-only">{label}</span>
            <ChevronDown size={15} aria-hidden className="group-open/more:rotate-180" />
          </summary>
          <ul className="mt-1 divide-y divide-line [&>li]:py-3">{entries.slice(1)}</ul>
        </details>
      )}
    </section>
  );
}

/** A patient changing a grant clears the old snapshot before the next server read resolves. */
export function SharedCare({
  link,
  revision,
  poll,
  t,
  zh,
}: {
  link: FamilyLink;
  revision: number;
  poll: number;
  t: UiText;
  zh: boolean;
}) {
  const [retry, setRetry] = useState(0);
  const key = [link.id, link.version, revision, retry].join("/");
  const [result, setResult] = useState<{ key: string; data?: Shared; error?: string } | null>(null);
  const granted = Object.values(link.grants).some(Boolean);
  useEffect(() => {
    setResult((previous) => (previous?.key === key ? previous : null));
    if (!granted) return;
    let current = true;
    familyApi
      .shared(link.id)
      .then((data) => {
        if (current) setResult({ key, data });
      })
      .catch((error) => {
        if (current) setResult({ key, error: error instanceof Error ? error.message : "" });
      });
    return () => {
      current = false;
    };
  }, [link.id, key, granted, poll]);
  const snapshot = result?.key === key ? result : null;
  const data = snapshot?.data;
  const grants = link.grants;
  if (!granted)
    return (
      <p className="border-t border-line py-4 leading-relaxed text-muted">
        {t(
          `${link.patient_name} hasn’t shared care information with you yet.`,
          `${link.patient_name}尚未与您分享照护信息。`,
        )}
      </p>
    );
  if (snapshot && !data)
    return (
      <Notice
        tone="warn"
        action={<Button onClick={() => setRetry((n) => n + 1)}>{t("Try again", "重试")}</Button>}
      >
        {snapshot.error || t("Unable to load shared care.", "无法加载分享内容。")}
      </Notice>
    );
  if (!data)
    return (
      <div className="min-h-24 border-t border-line pt-4">
        <Spinner label={t("Loading shared care", "正在加载分享内容")} />
      </div>
    );
  const locale = zh ? "zh-SG" : "en-SG";
  const appointments = grants.appointments ? (data.appointments ?? []) : [];
  const recaps = grants.summaries
    ? [...(data.recaps ?? [])].sort((a, b) => b.shared_at.localeCompare(a.shared_at))
    : [];
  const checkins = grants.checkins ? (data.checkins ?? []) : [];
  const instructions = grants.instructions ? (data.instructions ?? []) : [];
  const transcripts = grants.transcripts ? (data.transcripts ?? []) : [];
  if (![appointments, recaps, checkins, instructions, transcripts].some((entries) => entries.length)) {
    return (
      <div className="border-t border-line py-4">
        <p className="font-medium">{t("Nothing shared yet.", "尚无分享内容。")}</p>
        <p className="mt-1 text-sm leading-relaxed text-muted">
          {t(
            `Updates appear here when there’s something new in the categories ${link.patient_name} shares.`,
            `当${link.patient_name}开放的分享类别有新内容时，可在这里查看。`,
          )}
        </p>
      </div>
    );
  }

  return (
    <div data-testid="family-shared-care" className="min-w-0 break-words border-b border-line">
      <CareSection
        icon={<CalendarDays />}
        label={t("Upcoming appointments", "即将到来的预约")}
        t={t}
        entries={appointments.map((appointment) => (
          <li key={appointment.id} className="flex items-start gap-3">
            <time
              dateTime={appointment.starts_at}
              aria-hidden
              className="flex min-w-[54px] shrink-0 flex-col items-center rounded-md bg-sunken px-2.5 py-1.5 text-center leading-tight"
            >
              <span className="nums text-[23px] font-semibold">
                {new Intl.DateTimeFormat(locale, { day: "numeric", timeZone: appointment.timezone }).format(
                  new Date(appointment.starts_at),
                )}
              </span>
              <span className="text-caption">
                {new Intl.DateTimeFormat(locale, { month: "short", timeZone: appointment.timezone }).format(
                  new Date(appointment.starts_at),
                )}
              </span>
            </time>
            <div className="min-w-0">
              <p className="font-semibold">{appointment.clinician}</p>
              <p className="mt-0.5 text-sm leading-relaxed text-ink-2">
                {date(appointment.starts_at, zh, appointment.timezone)}
              </p>
              <p className="text-sm leading-relaxed text-muted">
                {[appointment.kind, appointment.location].filter(Boolean).join(" · ")}
              </p>
            </div>
          </li>
        ))}
      />
      <CareSection
        icon={<MessagesSquare />}
        label={t("Companion recaps", "陪伴聊天摘要")}
        t={t}
        entries={recaps.map((recap) => (
          <li key={recap.session_id}>
            <p className="whitespace-pre-line text-[16px] leading-relaxed">{recap.text}</p>
            <p className="mt-2 text-sm text-muted">
              {t(`Shared by ${link.patient_name}`, `由${link.patient_name}分享`)} ·{" "}
              <time dateTime={recap.shared_at}>{date(recap.shared_at, zh)}</time>
            </p>
          </li>
        ))}
      />
      <CareSection
        icon={<Heart />}
        label={t("Confirmed check-ins", "已确认的日常记录")}
        t={t}
        entries={checkins.map((checkin) => (
          <li key={checkin.local_date}>
            <p className="text-sm text-muted">
              <time dateTime={checkin.local_date}>
                {new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeZone: "UTC" }).format(
                  new Date(checkin.local_date + "T00:00:00Z"),
                )}
              </time>
            </p>
            <dl className="mt-2 grid gap-1.5">
              {checkinChoices.map((field) => {
                const value = checkin.values[field.key];
                if (value == null) return null;
                const option = field.opts.find((choice) => choice.v === value);
                return (
                  <div key={field.key} className="flex items-baseline justify-between gap-4">
                    <dt className="text-muted">{t(field.en, field.zh)}</dt>
                    <dd className="text-right font-medium">
                      {option ? t(option.en, option.zh) : String(value)}
                    </dd>
                  </div>
                );
              })}
            </dl>
          </li>
        ))}
      />
      <CareSection
        icon={<ClipboardCheck />}
        label={t("Clinician-approved instructions", "医护人员已批准的指示")}
        t={t}
        entries={instructions.map((instruction) => (
          <li key={instruction.id}>
            <p className="font-medium">{instruction.title}</p>
            <p className="mt-1 whitespace-pre-line leading-relaxed text-ink-2">{instruction.text}</p>
          </li>
        ))}
      />
      <CareSection
        icon={<FileText />}
        label={t("Shared transcripts", "已分享的完整聊天记录")}
        t={t}
        entries={transcripts.map((transcript) => (
          <li key={transcript.session_id}>
            <details className="group/transcript">
              <summary className="flex min-h-11 cursor-pointer list-none items-center justify-between gap-3 rounded-md font-medium">
                <time dateTime={transcript.ended_at}>{date(transcript.ended_at, zh)}</time>
                <ChevronDown aria-hidden size={17} className="group-open/transcript:rotate-180" />
              </summary>
              <ol className="mt-2 grid gap-3">
                {transcript.turns.map((turn, i) => (
                  <li key={i}>
                    <strong className="text-sm">
                      {turn.role === "patient" ? link.patient_name : t("AI companion", "AI 陪伴助手")}
                    </strong>
                    <p className="whitespace-pre-line leading-relaxed">{turn.text}</p>
                  </li>
                ))}
              </ol>
            </details>
          </li>
        ))}
      />
    </div>
  );
}
