"use client";
// Compact patient context: appointments (with a quiet "Reschedule… / Cancel… / New appointment…" that asks Kiro to
// prepare a suggestion), active reminders and current record facts.
import { BellRing, CalendarClock, CalendarPlus, MoreHorizontal, Pill, Stethoscope } from "lucide-react";
import { useEffect, useState } from "react";
import type { Conversation, PatientContext, Reminder, Slot, Suggestion } from "@kiro/contracts";
import { api, ApiError } from "@/lib/api";
import { languageName, personName, slotParts } from "@/lib/format";
import { Button, Dialog, IconButton, Menu, MenuItem, Notice, Skeleton, Spinner, cx } from "../ui";

const fmtDay = (d: string) => new Date(`${d}T00:00:00`).toLocaleDateString("en-SG", { weekday: "short", day: "numeric", month: "short" });

export function PatientTab({
  conv,
  canSchedule,
  ctx,
  error,
  reminders,
  hasOpenSuggestion,
  onSuggestion,
  onRetry,
}: {
  conv: Conversation;
  canSchedule: boolean;
  ctx: PatientContext | null;
  error: string | null;
  reminders: Reminder[];
  hasOpenSuggestion: boolean;
  onSuggestion: (s: Suggestion) => void;
  onRetry: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [picking, setPicking] = useState<null | { tool: "book" | "reschedule"; appointmentId?: string }>(null);
  if (error)
    return (
      <Notice tone="danger" action={<Button size="xs" onClick={onRetry}>Retry</Button>}>
        {error}
      </Notice>
    );
  if (!ctx)
    return (
      <div className="flex flex-col gap-3">
        <Skeleton className="h-16 rounded-xl" />
        <Skeleton className="h-32 rounded-xl" />
      </div>
    );

  async function suggest(tool: "book" | "reschedule" | "cancel", appointmentId?: string, slotId?: string) {
    setBusy(true);
    setErr(null);
    try {
      onSuggestion(await api.createSuggestion(conv.id, { tool, appointment_id: appointmentId ?? null, slot_id: slotId ?? null }));
    } catch (e) {
      setErr(
        e instanceof ApiError && e.code === "suggestion_open"
          ? "There is already an open proposal for this patient. Send or dismiss it first."
          : e instanceof Error
            ? e.message
            : "Couldn't prepare that.",
      );
    } finally {
      setBusy(false);
    }
  }

  const facts = ctx.facts.filter((f) => f.status === "active");
  const upcoming = ctx.appointments.filter((a) => a.status === "booked" && Date.parse(a.starts_at) > Date.now()).sort((a, b) => a.starts_at.localeCompare(b.starts_at));
  const activeReminders = reminders.filter((r) => r.status === "approved" || r.status === "active");

  return (
    <div className="flex flex-col gap-6" data-testid="patient-context">
      <SlotPicker
        open={canSchedule && !!picking}
        timezone={ctx.timezone}
        convId={conv.id}
        title={picking?.tool === "book" ? "New appointment" : "Reschedule"}
        onClose={() => setPicking(null)}
        onPick={(slot) => {
          const p = picking;
          setPicking(null);
          if (p) void suggest(p.tool, p.appointmentId, slot.id);
        }}
      />
      <div>
        <p className="text-[15px] font-semibold text-ink">{personName(ctx.display_name)}</p>
        <p className="text-caption text-muted">
          {languageName(ctx.preferred_language)} · {ctx.timezone.replace(/_/g, " ")}
          {ctx.reminders_opt_out && " · reminders off"}
        </p>
      </div>

      <section aria-labelledby="pt-appts">
        <div className="mb-2 flex items-center">
          <h3 id="pt-appts" className="text-caption font-medium text-muted">
            Appointments
          </h3>
          {canSchedule && (
            <Button
              size="xs"
              variant="ghost"
              className="-mr-2 ml-auto"
              icon={<CalendarPlus aria-hidden />}
              disabled={busy || hasOpenSuggestion}
              onClick={() => setPicking({ tool: "book" })}
              data-testid="new-appointment"
            >
              New appointment…
            </Button>
          )}
        </div>
        <p className="mb-2 text-caption text-muted">
          {canSchedule ? "Changes apply only to the Kiro calendar. Other calendars are not updated." : "Scheduling is off. Contact the clinic to confirm or change a time."}
        </p>
        {upcoming.length === 0 ? (
          <p className="text-sm text-muted">No upcoming appointments in Kiro.</p>
        ) : (
          <ul className="flex flex-col divide-y divide-line rounded-xl border border-line bg-surface">
            {upcoming.map((a) => {
              const p = slotParts(a.starts_at, a.ends_at, a.timezone);
              return (
                <li key={a.id} className="flex items-start gap-3 px-3.5 py-3">
                  <span aria-hidden className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-lg bg-sunken text-ink-2">
                    <CalendarClock className="size-4" />
                  </span>
                  <div className="min-w-0 flex-1">
                    <p className="text-sm font-medium text-ink">
                      {p.day} <span className="nums font-normal text-ink-2">· {p.time}</span>
                    </p>
                    <p className="truncate text-caption text-muted">
                      {a.kind} · {personName(a.clinician)}
                    </p>
                  </div>
                  {canSchedule && <Menu
                    label="Appointment actions"
                    trigger={(t) => (
                      <IconButton {...t} label={`Change ${a.kind}`} size="sm" disabled={busy || hasOpenSuggestion}>
                        <MoreHorizontal aria-hidden />
                      </IconButton>
                    )}
                  >
                    <MenuItem icon={<CalendarClock />} onSelect={() => setPicking({ tool: "reschedule", appointmentId: a.id })}>
                      Reschedule…
                    </MenuItem>
                    <MenuItem danger onSelect={() => void suggest("cancel", a.id)}>
                      Cancel…
                    </MenuItem>
                  </Menu>}
                </li>
              );
            })}
          </ul>
        )}
        {hasOpenSuggestion && <p className="mt-2 text-caption text-muted">A proposal is open in Kiro. Changes go through it.</p>}
        {err && (
          <p className="mt-2 text-caption text-danger" role="alert">
            {err}
          </p>
        )}
      </section>

      <section aria-labelledby="pt-rem">
        <h3 id="pt-rem" className="mb-2 text-caption font-medium text-muted">
          Reminders
        </h3>
        {activeReminders.length === 0 ? (
          <p className="text-sm text-muted">No active reminders.</p>
        ) : (
          <ul className="flex flex-col gap-2">
            {activeReminders.map((r) => (
              <li key={r.id} className="flex gap-3 rounded-xl border border-line bg-surface px-3.5 py-3" data-testid="reminder-card" data-status={r.status}>
                <BellRing aria-hidden className="mt-0.5 size-4 shrink-0 text-muted" />
                <div className="min-w-0">
                  <p className="nums text-sm font-medium text-ink">
                    {r.start_date === r.end_date ? fmtDay(r.start_date) : `${fmtDay(r.start_date)} – ${fmtDay(r.end_date)}`}
                    <span className="font-normal text-ink-2"> · {r.local_times.map((t) => t.slice(0, 5)).join(", ")}</span>
                  </p>
                  <p className="mt-0.5 line-clamp-2 text-caption text-muted">{r.staff_text}</p>
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section aria-labelledby="pt-rec">
        <h3 id="pt-rec" className="mb-2 text-caption font-medium text-muted">
          Record
        </h3>
        <ul className="flex flex-col gap-2">
          {facts.map((f) => (
            <li key={f.id} data-fact-id={f.id} className="flex gap-3 rounded-xl border border-line bg-surface px-3.5 py-3">
              <span aria-hidden className={cx("mt-0.5 shrink-0 text-muted")}>
                {f.fact_type.includes("medic") ? <Pill className="size-4" /> : <Stethoscope className="size-4" />}
              </span>
              <div className="min-w-0">
                <p className="text-sm font-medium text-ink">{f.title}</p>
                <p className="mt-0.5 text-sm leading-relaxed text-ink-2">{f.content}</p>
                <p className="mt-1 text-[12px] text-muted">
                  {f.provenance === "clinician_recorded" ? "Clinician" : "Patient-reported"} · {f.effective_date}
                </p>
              </div>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}

function SlotPicker({ open, convId, timezone, title, onClose, onPick }: { open: boolean; convId: string; timezone: string; title: string; onClose: () => void; onPick: (s: Slot) => void }) {
  const [slots, setSlots] = useState<Slot[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    if (!open) return;
    setSlots(null);
    setErr(null);
    api
      .availability(convId)
      .then((xs) => setSlots(xs.filter((x) => x.available)))
      .catch((e) => setErr(e instanceof Error ? e.message : "Couldn't load free times"));
  }, [open, convId]);
  return (
    <Dialog open={open} onClose={onClose} title={title} description={`Pick a time in ${timezone}. Kiro prepares the offer for you to send.`} size="sm">
      {err ? (
        <p className="text-sm text-danger">{err}</p>
      ) : !slots ? (
        <Spinner label="Loading free times" />
      ) : slots.length === 0 ? (
        <p className="text-sm text-muted">No free times in the next 21 days.</p>
      ) : (
        <ul className="-mx-2 flex flex-col">
          {slots.map((o) => {
            const p = slotParts(o.starts_at, o.ends_at, timezone);
            return (
              <li key={o.id}>
                <button type="button" onClick={() => onPick(o)} className="flex w-full items-center gap-3 rounded-lg px-2 py-2.5 text-left hover:bg-sunken" data-testid="pick-slot">
                  <span className="min-w-0 flex-1">
                    <span className="block text-sm font-medium text-ink">
                      {p.day} <span className="nums font-normal text-ink-2">· {p.time}</span>
                    </span>
                    <span className="block truncate text-caption text-muted">
                      {personName(o.clinician)} · {personName(o.location)}
                    </span>
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </Dialog>
  );
}
