"use client";
// The Kiro side panel: Kiro's live work for the open conversation. Calm sections, not a wall of buttons.
import { X } from "lucide-react";
import type { CheckIn, CompanionAlert, Conversation, Insights, PatientContext, Reminder, Suggestion } from "@kiro/contracts";
import { personName } from "@/lib/format";
import { KiroAvatar } from "../brand/KiroAvatar";
import { IconButton, TabPanel, Tabs } from "../ui";
import { InsightsSection } from "./Insights";
import { PatientTab } from "./PatientTab";
import { SuggestionList, isOpenSuggestion } from "./Suggestions";
import { WellbeingTab } from "./WellbeingTab";

export type PanelTab = "kiro" | "wellbeing" | "patient";

export function KiroPanel({
  conv,
  canSchedule,
  tab,
  onTab,
  suggestions,
  freshIds,
  onSuggestion,
  insights,
  insightsLoading,
  alerts,
  checkins,
  ctx,
  ctxErr,
  reloadCtx,
  reminders,
  onCallBack,
  onClose,
}: {
  conv: Conversation;
  canSchedule: boolean;
  tab: PanelTab;
  onTab: (t: PanelTab) => void;
  suggestions: Suggestion[];
  freshIds: Set<string>;
  onSuggestion: (s: Suggestion) => void;
  insights: Insights | null;
  insightsLoading: boolean;
  alerts: Record<string, CompanionAlert>;
  checkins: Record<string, CheckIn>;
  ctx: PatientContext | null;
  ctxErr: string | null;
  reloadCtx: () => void;
  reminders: Reminder[];
  onCallBack: () => void;
  onClose?: () => void;
}) {
  const pending = suggestions.filter((s) => s.status === "pending").length;
  const openAlerts = Object.values(alerts).filter((a) => a.status === "open").length || conv.open_alerts;
  const urgent = conv.urgent_alerts > 0 || Object.values(alerts).some((a) => a.status === "open" && a.severity === "urgent");
  const idBase = "kiro-panel";
  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="kiro-panel">
      <div className="flex h-14 shrink-0 items-center gap-2.5 px-5">
        <KiroAvatar size={26} state="idle" />
        <p className="text-[15px] font-semibold tracking-tight text-ink">Kiro</p>
        {onClose && (
          <IconButton label="Close Kiro panel" size="sm" className="ml-auto" onClick={onClose}>
            <X aria-hidden />
          </IconButton>
        )}
      </div>
      <Tabs<PanelTab>
        idBase={idBase}
        value={tab}
        onChange={onTab}
        size="sm"
        aria-label="Kiro panel"
        className="shrink-0 px-5"
        items={[
          { id: "kiro", label: "Assist", count: pending },
          { id: "wellbeing", label: urgent ? <span className="inline-flex items-center gap-1.5">Wellbeing<span aria-hidden className="size-1.5 rounded-full bg-danger" /><span className="sr-only">(urgent)</span></span> : "Wellbeing", count: urgent ? undefined : openAlerts },
          { id: "patient", label: "Patient" },
        ]}
      />
      <div className="scroll-quiet min-h-0 flex-1 overflow-y-auto px-5 pt-5 pb-8 focus-visible:outline-offset-[-2px]" tabIndex={0} aria-label="Kiro panel content">
        <TabPanel idBase={idBase} id="kiro" hidden={tab !== "kiro"}>
          {canSchedule && (
            <section aria-labelledby="kp-sugg" className="mb-7">
              <h3 id="kp-sugg" className="mb-2.5 flex items-center text-caption font-medium text-muted">
                Suggestions · Kiro calendar only
              </h3>
              <SuggestionList items={suggestions} patientName={personName(conv.patient.display_name)} onUpdate={onSuggestion} freshIds={freshIds} />
            </section>
          )}
          <section aria-labelledby="kp-notes">
            <h3 id="kp-notes" className="mb-2.5 text-caption font-medium text-muted">
              Notes
            </h3>
            <InsightsSection insights={insights} loading={insightsLoading} />
          </section>
        </TabPanel>
        <TabPanel idBase={idBase} id="wellbeing" hidden={tab !== "wellbeing"}>
          {tab === "wellbeing" && <WellbeingTab key={conv.id} conv={conv} liveAlerts={alerts} liveCheckins={checkins} onCallBack={onCallBack} />}
        </TabPanel>
        <TabPanel idBase={idBase} id="patient" hidden={tab !== "patient"}>
          {tab === "patient" && (
            <PatientTab
              conv={conv}
              canSchedule={canSchedule}
              ctx={ctx}
              error={ctxErr}
              reminders={reminders}
              hasOpenSuggestion={suggestions.some(isOpenSuggestion)}
              onSuggestion={(s) => {
                onSuggestion(s);
                onTab("kiro");
              }}
              onRetry={reloadCtx}
            />
          )}
        </TabPanel>
      </div>
    </div>
  );
}
