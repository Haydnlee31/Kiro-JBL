"use client";
// Staff view of Kiro Companion data for one patient: alerts (safety-relevant, stay prominent), a 7-day check-in strip,
// and companion conversations. Compact by design.
import { AlertOctagon, Check, ChevronDown, ChevronRight, PhoneCall } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import type { CheckIn, CompanionAlert, CompanionSessionDetail, Conversation, Wellbeing } from "@kiro/contracts";
import { api, ApiError } from "@/lib/api";
import { agoShort } from "@/lib/format";
import { KiroAvatar } from "../brand/KiroAvatar";
import { Badge, Button, Notice, Skeleton, Spinner, cx } from "../ui";

const KIND_LABEL: Record<string, string> = {
  self_harm: "Possible self-harm",
  medical_emergency: "Possible emergency",
  fall: "Fall or injury",
  medication_problem: "Medication error",
  medication_question: "Medicine question",
  asked_for_nurse: "Asked for the nurse",
  low_mood: "Low mood",
  loneliness: "Loneliness",
  pain: "Pain",
  sleep: "Sleep",
  appetite: "Appetite",
  missed_medication: "Missed medicine",
  confusion: "Confusion",
  low_mood_trend: "Low mood for several days",
  appetite_trend: "Eating less for several days",
  missed_medication_trend: "Missing medicine repeatedly",
  pain_trend: "Severe pain for several days",
  quiet_trend: "No check-in for 3 days",
};

export function alertLabel(kind: string) {
  return KIND_LABEL[kind] ?? kind.replace(/_/g, " ");
}

/** Merge the REST snapshot with live events (newest version wins). */
export function useWellbeing(conv: Conversation, liveAlerts: Record<string, CompanionAlert>, liveCheckins: Record<string, CheckIn>) {
  const [data, setData] = useState<Wellbeing | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const load = useCallback(() => {
    setErr(null);
    api
      .wellbeing(conv.patient_id)
      .then(setData)
      .catch((e) => setErr(e instanceof Error ? e.message : "Couldn't load wellbeing"));
  }, [conv.patient_id]);
  useEffect(load, [load]);
  const alerts = useMemo(() => {
    const m = new Map<string, CompanionAlert>();
    data?.alerts.forEach((a) => m.set(a.id, a));
    Object.values(liveAlerts).forEach((a) => {
      const prev = m.get(a.id);
      if (!prev || a.version >= prev.version) m.set(a.id, { ...a, quote: a.quote ?? prev?.quote ?? null });
    });
    const rank = (a: CompanionAlert) => (a.status === "open" ? 0 : a.status === "acknowledged" ? 1 : 2) * 10 + (a.severity === "urgent" ? 0 : 1);
    return [...m.values()].sort((a, b) => rank(a) - rank(b) || b.created_at.localeCompare(a.created_at));
  }, [data, liveAlerts]);
  const checkins = useMemo(() => {
    const m = new Map<string, CheckIn>();
    data?.checkins.forEach((c) => m.set(c.id, c));
    Object.values(liveCheckins).forEach((c) => {
      const prev = m.get(c.id);
      if (!prev || c.version >= prev.version) m.set(c.id, { ...c, highlights: c.highlights?.length ? c.highlights : prev?.highlights ?? [] });
    });
    return [...m.values()].sort((a, b) => a.local_date.localeCompare(b.local_date));
  }, [data, liveCheckins]);
  const patchAlert = (x: CompanionAlert) => setData((d) => (d ? { ...d, alerts: d.alerts.map((y) => (y.id === x.id ? x : y)) } : d));
  return { data, err, load, alerts, checkins, patchAlert };
}

export function WellbeingTab({
  conv,
  liveAlerts,
  liveCheckins,
  onCallBack,
}: {
  conv: Conversation;
  liveAlerts: Record<string, CompanionAlert>;
  liveCheckins: Record<string, CheckIn>;
  onCallBack: () => void;
}) {
  const { data, err, load, alerts, checkins, patchAlert } = useWellbeing(conv, liveAlerts, liveCheckins);
  const [showHandled, setShowHandled] = useState(false);
  if (err)
    return (
      <Notice tone="danger" action={<Button size="xs" onClick={load}>Retry</Button>}>
        {err}
      </Notice>
    );
  if (!data)
    return (
      <div className="flex flex-col gap-3">
        <Skeleton className="h-20 rounded-xl" />
        <Skeleton className="h-28 rounded-xl" />
      </div>
    );
  const active = alerts.filter((a) => a.status !== "resolved");
  const handled = alerts.filter((a) => a.status === "resolved");
  const highlights = [...checkins].reverse().flatMap((c) => (c.highlights ?? []).map((h) => ({ d: c.local_date, h }))).slice(0, 4);

  return (
    <div className="flex flex-col gap-6" data-testid="wellbeing">
      <div className="flex items-center gap-2.5">
        <KiroAvatar size={22} state={data.profile.enabled ? "idle" : "offline"} />
        <p className="text-sm text-ink-2">
          <span className="font-medium text-ink">Kiro Companion</span> · {data.profile.enabled ? "on" : "off"}
          {data.profile.enabled && data.profile.nudges_enabled && <span className="text-muted"> · check-in ~{data.profile.checkin_time}</span>}
        </p>
        {data.streak_days > 1 && (
          <Badge size="sm" className="ml-auto">
            {data.streak_days}-day streak
          </Badge>
        )}
      </div>

      <section aria-label="Alerts">
        <h3 className="mb-2 text-caption font-medium text-muted">Alerts</h3>
        {active.length === 0 ? (
          <p className="text-sm text-muted">Nothing needs attention.</p>
        ) : (
          <ul className="flex flex-col gap-2">
            {active.map((a) => (
              <AlertRow key={a.id} a={a} onCallBack={onCallBack} onChange={patchAlert} />
            ))}
          </ul>
        )}
        {handled.length > 0 && (
          <>
            <button
              type="button"
              className="mt-2 inline-flex items-center gap-1 text-caption font-medium text-muted hover:text-ink"
              aria-expanded={showHandled}
              onClick={() => setShowHandled((x) => !x)}
            >
              {showHandled ? <ChevronDown aria-hidden className="size-3.5" /> : <ChevronRight aria-hidden className="size-3.5" />}
              {handled.length} resolved
            </button>
            {showHandled && (
              <ul className="mt-2 flex flex-col gap-2">
                {handled.map((a) => (
                  <AlertRow key={a.id} a={a} onCallBack={onCallBack} onChange={patchAlert} />
                ))}
              </ul>
            )}
          </>
        )}
      </section>

      <section aria-label="Check-ins">
        <h3 className="mb-2 text-caption font-medium text-muted">Check-ins · last 7 days</h3>
        {checkins.length === 0 ? <p className="text-sm text-muted">No check-ins yet.</p> : <CheckinGrid checkins={checkins} />}
        {highlights.length > 0 && (
          <ul className="mt-3 flex flex-col gap-1.5">
            {highlights.map((x, i) => (
              <li key={i} className="flex gap-2 text-sm text-ink-2">
                <span className="nums w-12 shrink-0 text-caption text-muted">
                  {new Date(x.d + "T00:00:00").toLocaleDateString("en-SG", { weekday: "short" })}
                </span>
                <span>{x.h}</span>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section aria-label="Companion conversations">
        <h3 className="mb-2 text-caption font-medium text-muted">Conversations with Kiro</h3>
        {data.sessions.length === 0 ? (
          <p className="text-sm text-muted">None yet.</p>
        ) : (
          <ul className="flex flex-col divide-y divide-line rounded-xl border border-line bg-surface">
            {data.sessions.slice(0, 8).map((s) => (
              <SessionRow
                key={s.id}
                id={s.id}
                label={new Date(s.started_at).toLocaleString("en-SG", { weekday: "short", day: "numeric", month: "short", hour: "numeric", minute: "2-digit" })}
                mode={s.mode}
                live={s.status === "active"}
                escalated={s.escalated}
              />
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}

function AlertRow({ a, onChange, onCallBack }: { a: CompanionAlert; onChange: (a: CompanionAlert) => void; onCallBack: () => void }) {
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  async function act(action: "acknowledge" | "resolve") {
    setBusy(action);
    setErr(null);
    try {
      onChange(await api.alertAction(a.id, action, a.version));
    } catch (e) {
      setErr(e instanceof ApiError && e.status === 409 ? "Someone else already handled this." : e instanceof Error ? e.message : "Failed");
    } finally {
      setBusy(null);
    }
  }
  const urgent = a.severity === "urgent";
  const resolved = a.status === "resolved";
  return (
    <li
      className={cx(
        "rounded-xl border px-3.5 py-3",
        resolved ? "border-line bg-sunken/50" : urgent ? "border-danger/30 bg-danger-soft" : "border-line bg-surface shadow-card",
      )}
      data-testid="alert-row"
      data-severity={a.severity}
      data-status={a.status}
    >
      <div className="flex items-center gap-2">
        {urgent ? <AlertOctagon aria-hidden className="size-4 shrink-0 text-danger" /> : <span aria-hidden className="size-1.5 shrink-0 rounded-full bg-warn" />}
        <p className={cx("text-sm font-medium", resolved ? "text-ink-2" : "text-ink")}>
          {urgent && <span className="sr-only">Urgent: </span>}
          {alertLabel(a.kind)}
        </p>
        <span className="ml-auto shrink-0 text-caption text-muted">{agoShort(a.created_at)}</span>
      </div>
      {a.quote && (
        <p className="mt-1.5 text-sm text-ink-2">
          <span className="sr-only">Patient said: </span>“{a.quote}”
        </p>
      )}
      {a.detail && !a.quote && <p className="mt-1 text-sm text-ink-2">{a.detail}</p>}
      {!resolved && (
        <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
          <Button size="xs" variant={urgent ? "primary" : "secondary"} onClick={onCallBack} icon={<PhoneCall aria-hidden />}>
            Call
          </Button>
          {a.status === "open" && (
            <Button size="xs" variant="ghost" loading={busy === "acknowledge"} disabled={!!busy} onClick={() => void act("acknowledge")} data-testid="ack-alert">
              Acknowledge
            </Button>
          )}
          <Button size="xs" variant="ghost" loading={busy === "resolve"} disabled={!!busy} onClick={() => void act("resolve")} icon={<Check aria-hidden />} data-testid="resolve-alert">
            Resolve
          </Button>
          {a.status === "acknowledged" && <span className="ml-auto text-caption text-muted">Acknowledged</span>}
        </div>
      )}
      {err && <p className="mt-1.5 text-caption text-danger">{err}</p>}
    </li>
  );
}

const ROWS: { key: "mood" | "sleep" | "appetite" | "pain" | "medication"; label: string; fmt: (v: unknown) => [string, boolean] }[] = [
  { key: "mood", label: "Mood", fmt: (v) => [v == null ? "" : `${v}/5`, typeof v === "number" && v <= 2] },
  { key: "sleep", label: "Sleep", fmt: (v) => [String(v ?? ""), v === "poor"] },
  { key: "appetite", label: "Meals", fmt: (v) => [v === "reduced" ? "less" : String(v ?? ""), v === "poor"] },
  { key: "pain", label: "Pain", fmt: (v) => [String(v ?? ""), v === "severe"] },
  { key: "medication", label: "Medicine", fmt: (v) => [v === "not_taken" ? "missed" : v === "taken" ? "taken" : String(v ?? ""), v === "not_taken"] },
];

function CheckinGrid({ checkins }: { checkins: CheckIn[] }) {
  const days = checkins.slice(-7);
  return (
    <div className="overflow-x-auto rounded-xl border border-line bg-surface p-2 scroll-quiet">
      <table className="w-full border-separate border-spacing-[3px] text-[12px]" data-testid="checkin-grid">
        <thead>
          <tr>
            <th className="sr-only">Measure</th>
            {days.map((d) => (
              <th key={d.id} scope="col" className="pb-1 font-medium text-muted">
                {new Date(d.local_date + "T00:00:00").toLocaleDateString("en-SG", { weekday: "narrow" })}
                <span className="sr-only"> {d.local_date}</span>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {ROWS.map((r) => (
            <tr key={r.key}>
              <th scope="row" className="pr-1 text-left font-medium whitespace-nowrap text-ink-2">
                {r.label}
              </th>
              {days.map((d) => {
                const [txt, bad] = r.fmt(d[r.key]);
                return (
                  <td
                    key={d.id}
                    className={cx(
                      "h-7 min-w-10 rounded-[6px] px-1 text-center",
                      !txt ? "text-faint" : bad ? "bg-warn-soft font-medium text-warn" : "bg-sunken text-ink-2",
                      txt && d.status !== "confirmed" && "bg-transparent ring-1 ring-inset ring-dashed ring-line-strong",
                    )}
                    title={d.status === "confirmed" ? "Confirmed by the patient" : "From conversation, not yet confirmed"}
                  >
                    {txt || "·"}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function SessionRow({ id, label, mode, live, escalated }: { id: string; label: string; mode: string; live: boolean; escalated: boolean }) {
  const [open, setOpen] = useState(false);
  const [detail, setDetail] = useState<CompanionSessionDetail | null>(null);
  useEffect(() => {
    if (open && !detail) void api.companionSession(id).then(setDetail).catch(() => {});
  }, [open, detail, id]);
  return (
    <li>
      <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open} className="flex w-full items-center gap-2 px-3 py-2.5 text-left text-sm text-ink hover:bg-sunken/60">
        {open ? <ChevronDown aria-hidden className="size-4 text-muted" /> : <ChevronRight aria-hidden className="size-4 text-muted" />}
        <span className="nums">{label}</span>
        <span className="text-muted">· {mode}</span>
        {live && <Badge size="sm" tone="accent">Live</Badge>}
        {escalated && (
          <Badge size="sm" tone="danger" className="ml-auto">
            Escalated
          </Badge>
        )}
      </button>
      {open && (
        <div className="border-t border-line px-3 py-2.5">
          {!detail ? (
            <Spinner size="sm" label="Loading" />
          ) : detail.turns.length === 0 ? (
            <p className="text-sm text-muted">No messages.</p>
          ) : (
            <ol className="flex flex-col gap-2">
              {detail.turns.map((t) => (
                <li key={t.id} className="flex gap-2 text-sm">
                  <span className={cx("w-14 shrink-0 text-caption font-medium", t.role === "kiro" ? "text-muted" : "text-ink")}>{t.role === "kiro" ? "Kiro" : "Patient"}</span>
                  <span lang={t.language} className="text-ink-2">
                    {t.text}
                  </span>
                </li>
              ))}
            </ol>
          )}
        </div>
      )}
    </li>
  );
}

/** Safety-relevant: an open urgent alert anywhere stays visible at the top of the console. */
export function UrgentAlertBanner({
  count,
  alert,
  patientName,
  onOpen,
  onCallBack,
}: {
  count: number;
  alert?: CompanionAlert;
  patientName: string;
  onOpen: () => void;
  onCallBack: () => void;
}) {
  return (
    <div role="alert" className="anim-in flex items-center gap-3 border-b border-danger/20 bg-danger-soft px-4 py-2.5 sm:px-5" data-testid="urgent-alert-banner">
      <AlertOctagon aria-hidden className="size-[18px] shrink-0 text-danger" />
      <div className="min-w-0 flex-1">
        <p className="truncate text-sm font-medium text-ink">
          {patientName} · {alert ? alertLabel(alert.kind) : "Urgent wellbeing alert"}
          {count > 1 && <span className="font-normal text-ink-2"> · +{count - 1} more</span>}
        </p>
        {alert?.quote && <p className="truncate text-caption text-ink-2">“{alert.quote}”</p>}
      </div>
      <Button size="xs" variant="primary" onClick={onCallBack} icon={<PhoneCall aria-hidden />}>
        Call
      </Button>
      <Button size="xs" variant="secondary" onClick={onOpen} data-testid="open-alert">
        Review
      </Button>
    </div>
  );
}
