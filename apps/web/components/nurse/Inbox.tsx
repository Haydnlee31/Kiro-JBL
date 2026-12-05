"use client";
import { Phone, PhoneIncoming, PhoneMissed } from "lucide-react";
import type { Conversation } from "@kiro/contracts";
import { inboxTime, personName } from "@/lib/format";
import { type ConvState, TERMINAL_CALL } from "@/lib/store";
import { KiroAvatar } from "../brand/KiroAvatar";
import { Avatar, EmptyState, cx } from "../ui";

export function Inbox({
  convs,
  state,
  selectedId,
  unread,
  onSelect,
}: {
  convs: Conversation[];
  state: Record<string, ConvState>;
  selectedId: string | null;
  unread: Record<string, number>;
  onSelect: (id: string) => void;
}) {
  if (convs.length === 0) return <EmptyState size="sm" title="No patients yet">Patients assigned to you appear here.</EmptyState>;
  return (
    <ul className="flex flex-col gap-0.5 px-2" data-testid="conversation-list">
      {convs.map((cv) => {
        const cs = state[cv.id];
        const calls = cs ? Object.values(cs.calls).sort((a, b) => b.created_at.localeCompare(a.created_at)) : [];
        const ringing = calls.some((x) => x.status === "ringing");
        const live = calls.some((x) => ["accepted", "active", "reconnecting"].includes(x.status)) || (!ringing && !!cv.open_call_id);
        const last = calls[0];
        const missed =
          !ringing && !live && !!last && TERMINAL_CALL.has(last.status) && (last.status === "missed" || last.status === "declined") && Date.now() - new Date(last.created_at).getTime() < 86_400_000 && last.caller.role === "patient";
        const localSugg = cs ? Object.values(cs.suggestions) : [];
        const kiro = localSugg.length ? localSugg.filter((s) => s.status === "pending").length : cv.open_suggestions;
        const urgent = cv.urgent_alerts > 0 || (cs ? Object.values(cs.alerts).some((a) => a.status === "open" && a.severity === "urgent") : false);
        const n = unread[cv.id] ?? 0;
        const name = personName(cv.patient.display_name);
        const selected = cv.id === selectedId;
        const preview = ringing ? "Calling you…" : live ? "On a call" : cv.last_message_preview ?? "No messages yet";
        return (
          <li key={cv.id}>
            <button
              type="button"
              onClick={() => onSelect(cv.id)}
              aria-current={selected ? "true" : undefined}
              data-testid={`conv-${cv.patient.display_name.replace(/\s+/g, "-").toLowerCase()}`}
              className={cx(
                "flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left transition-colors duration-150",
                selected ? "bg-surface shadow-card ring-1 ring-line" : "hover:bg-sunken",
              )}
            >
              <span className="relative">
                <Avatar name={name} size="md" />
                {urgent && (
                  <span className="absolute -top-0.5 -right-0.5 size-3 rounded-full border-2 border-bg bg-danger" data-testid="conv-urgent">
                    <span className="sr-only">Urgent wellbeing alert</span>
                  </span>
                )}
              </span>
              <span className="min-w-0 flex-1">
                <span className="flex items-center gap-2">
                  <span className={cx("truncate text-sm text-ink", n > 0 || ringing ? "font-semibold" : "font-medium")}>{name}</span>
                  <span className="nums ml-auto shrink-0 text-[12px] text-muted">{inboxTime(cv.last_message_at)}</span>
                </span>
                <span className="mt-0.5 flex items-center gap-1.5">
                  {ringing ? (
                    <PhoneIncoming aria-hidden className="anim-pulse size-3.5 shrink-0 text-accent" />
                  ) : live ? (
                    <Phone aria-hidden className="size-3.5 shrink-0 text-success" />
                  ) : missed ? (
                    <PhoneMissed aria-hidden className="size-3.5 shrink-0 text-danger" />
                  ) : null}
                  <span className={cx("truncate text-caption", n > 0 ? "text-ink-2" : ringing ? "text-accent-ink" : "text-muted")}>
                    {missed && !ringing && !live ? "Missed call" : preview}
                  </span>
                  <span className="ml-auto flex shrink-0 items-center gap-1.5">
                    {kiro > 0 && (
                      <span className="inline-flex items-center gap-1 rounded-full bg-dawn-soft py-0.5 pr-1.5 pl-0.5 text-[11px] font-semibold text-ink-2 ring-1 ring-line ring-inset" data-testid="conv-kiro">
                        <KiroAvatar size={14} />
                        <span className="nums">{kiro}</span>
                        <span className="sr-only">Kiro suggestion waiting</span>
                      </span>
                    )}
                    {n > 0 && (
                      <span className="nums inline-flex h-[18px] min-w-[18px] items-center justify-center rounded-full bg-ink px-1 text-[11px] font-semibold text-bg">
                        {n}
                        <span className="sr-only"> unread</span>
                      </span>
                    )}
                  </span>
                </span>
              </span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}
