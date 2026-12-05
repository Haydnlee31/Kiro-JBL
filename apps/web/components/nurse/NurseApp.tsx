"use client";
// Care-team console: Inbox · Conversation · Kiro. Kiro works proactively in the background (suggestions, notes);
// the nurse talks to the patient and taps once to send what Kiro prepared.
import { ArrowLeft, Check, Mic, PhoneCall, PhoneOutgoing, WifiOff } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import type { Call, Conversation, PatientContext, Suggestion } from "@kiro/contracts";
import { acceptRinging, api, ApiError, request } from "@/lib/api";
import { useCallMedia } from "@/lib/call";
import { useEventStream } from "@/lib/events";
import { agoShort, endReasonLabel, languageName, personName, slotParts } from "@/lib/format";
import { useSession } from "@/lib/session";
import { Store, TERMINAL_CALL, sortedMessages, sortedSegments, sortedSuggestions, useConv } from "@/lib/store";
import { useIncomingCue } from "../Captions";
import { KiroAvatar } from "../brand/KiroAvatar";
import { KiroLogo } from "../brand/Logo";
import { Avatar, Button, EmptyState, IconButton, Notice, Skeleton, cx, useToast } from "../ui";
import { IncomingCalls, LiveCall } from "./CallPanel";
import { StaffComposer, Timeline, openReplyDraft } from "./ChatPane";
import { Inbox } from "./Inbox";
import { KiroPanel, type PanelTab } from "./KiroPanel";
import { MyVoiceDialog } from "../MyVoiceDialog";
import { SettingsMenu } from "./SettingsMenu";
import { UrgentAlertBanner } from "./WellbeingTab";
import { useCallPanelData } from "./call/useCallPanelData";

const LIVE = ["accepted", "active", "reconnecting"];

export function NurseApp() {
  const { me, error: sessionError, signOut } = useSession("staff");
  const [voiceOpen, setVoiceOpen] = useState(false);
  const [hasVoice, setHasVoice] = useState(false);
  useEffect(() => {
    if (!me) return;
    void request<{ has_voice: boolean }>("GET", "/v1/me/voice")
      .then((v) => setHasVoice(!!v.has_voice))
      .catch(() => {});
  }, [me]);
  const { toast } = useToast();
  const store = useMemo(() => {
    const s = new Store();
    s.viewerLanguage = "en";
    return s;
  }, []);
  const [convs, setConvs] = useState<Conversation[] | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [mobileShowChat, setMobileShowChat] = useState(false);
  const [sheetOpen, setSheetOpen] = useState(false);
  const [tab, setTab] = useState<PanelTab>("kiro");
  const [ctx, setCtx] = useState<PatientContext | null>(null);
  const ctxRequest = useRef(0);
  const [ctxErr, setCtxErr] = useState<string | null>(null);
  const [insightsLoading, setInsightsLoading] = useState(false);
  const [callBusy, setCallBusy] = useState(false);
  const [callError, setCallError] = useState<{ id: string; message: string } | null>(null);
  const [loadErr, setLoadErr] = useState<string | null>(null);
  const [unread, setUnread] = useState<Record<string, number>>({});
  const [freshIds, setFreshIds] = useState<Set<string>>(() => new Set());
  const [panelReload, setPanelReload] = useState(0); // refetch the call panels' record and wellbeing after a resync
  const state = useSyncExternalStore(store.subscribe, store.get, store.get);
  const c = useConv(store, selectedId);
  const conv = convs?.find((x) => x.id === selectedId) ?? null;
  const selectedRef = useRef<string | null>(null);
  selectedRef.current = selectedId;
  const convsRef = useRef<Conversation[] | null>(null);
  convsRef.current = convs;

  const refreshTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const scheduleConvRefresh = useCallback(() => {
    if (refreshTimer.current) clearTimeout(refreshTimer.current);
    refreshTimer.current = setTimeout(() => void api.conversations().then(setConvs).catch(() => {}), 400);
  }, []);

  const loadConvSnapshot = useCallback(
    async (id: string) => {
      setInsightsLoading(true);
      const [msgs, calls, cbs, sugg, drafts, rems] = await Promise.all([
        api.messages(id),
        api.calls(id),
        api.callbacks(id),
        api.suggestions(id).catch(() => []),
        api.drafts(id).catch(() => []),
        api.reminders(id).catch(() => []),
      ]);
      store.setMessages(id, msgs.items);
      calls.forEach((x) => store.upsertCall(x));
      cbs.forEach((x) => store.upsertCallback(x));
      store.setSuggestions(id, sugg);
      drafts.forEach((d) => store.upsertDraft(d));
      rems.forEach((r) => store.upsertReminder(r));
      void api
        .insights(id)
        .then((x) => store.setInsights(x))
        .catch(() => {})
        .finally(() => setInsightsLoading(false));
    },
    [store],
  );

  const convName = (id: string) => personName(convsRef.current?.find((x) => x.id === id)?.patient.display_name) || "Patient";

  function noticeSuggestion(prev: Suggestion | undefined, s: Suggestion) {
    const visible = s.conversation_id === selectedRef.current;
    if (s.status === "pending" && (!prev || prev.status !== "pending")) {
      if (visible) setFreshIds((f) => new Set(f).add(s.id));
      if (!visible || window.matchMedia?.("(max-width: 1279px)").matches)
        toast({
          title: `Kiro · ${convName(s.conversation_id)}`,
          description: s.rationale,
          icon: <KiroAvatar size={20} />,
          duration: 8000,
          action: {
            label: "Review",
            onClick: () => {
              selectConv(s.conversation_id);
              setTab("kiro");
              setSheetOpen(true);
            },
          },
        });
    } else if (prev && prev.status !== s.status) {
      const who = convName(s.conversation_id);
      if (s.status === "booked") {
        const when = s.starts_at ? slotParts(s.starts_at, s.ends_at, s.timezone) : null;
        toast({
          title: `${who} accepted`,
          description: s.tool === "cancel" ? "Appointment cancelled." : `Booked${when ? ` ${when.day}, ${when.time}` : ""}. Reminders are on.`,
          tone: "success",
        });
      } else if (s.status === "declined") toast({ title: `${who} declined the new time`, description: "Kiro will pick up anything they ask next." });
    }
  }

  const { stream, status: streamStatus } = useEventStream(!!me, (m) => {
    if (m.kind === "event") {
      const ev = m.event;
      const ty = ev.type;
      if (ty === "suggestion.updated") {
        const s = (ev.payload as { suggestion: Suggestion }).suggestion;
        const prev = store.conv(s.conversation_id).suggestions[s.id];
        store.apply(ev);
        noticeSuggestion(prev, s);
        scheduleConvRefresh();
        return;
      }
      if (ty === "message.created") {
        const msg = (ev.payload as { message: { sender_role: string; id: string; conversation_id: string } }).message;
        const known = !!store.conv(msg.conversation_id).messages[msg.id];
        if (!known && msg.sender_role === "patient" && msg.conversation_id !== selectedRef.current)
          setUnread((u) => ({ ...u, [msg.conversation_id]: (u[msg.conversation_id] ?? 0) + 1 }));
      }
      store.apply(ev);
      if (ty === "message.created" || ty === "callback.updated" || ty === "companion.alert.updated" || ty.startsWith("call.")) scheduleConvRefresh();
      if (ty === "action.updated" && ev.conversation_id === selectedRef.current) {
        const st = (ev.payload as { action: { status: string } }).action.status;
        if (st === "succeeded" || st === "failed") loadCtx();
      }
    } else if (m.kind === "resync" || m.kind === "reconnected") {
      scheduleConvRefresh();
      setPanelReload((n) => n + 1);
      if (selectedRef.current) void loadConvSnapshot(selectedRef.current).catch(() => {});
      convsRef.current?.forEach((cv) => void api.calls(cv.id).then((cs) => cs.forEach((x) => store.upsertCall(x))).catch(() => {}));
    }
  });

  // initial load: track every conversation BEFORE fetching snapshots
  useEffect(() => {
    if (!me) return;
    (async () => {
      try {
        const list = await api.conversations();
        list.forEach((cv) => stream.current?.track(cv.id, cv.last_sequence));
        setConvs(list);
        await Promise.all(list.map((cv) => api.calls(cv.id).then((cs) => cs.forEach((x) => store.upsertCall(x)))));
        if (list[0]) setSelectedId((s) => s ?? list[0].id);
      } catch (e) {
        setLoadErr(e instanceof Error ? e.message : "Couldn't load conversations");
      }
    })();
  }, [me, store, stream]);

  const loadCtx = useCallback(() => {
    if (!conv) return;
    const request = ++ctxRequest.current;
    setCtxErr(null);
    api
      .patientContext(conv.patient_id)
      .then((next) => {
        if (request === ctxRequest.current && selectedRef.current === conv.id) setCtx(next);
      })
      .catch((e) => {
        if (request === ctxRequest.current && selectedRef.current === conv.id) {
          setCtxErr(e instanceof Error ? e.message : "Couldn't load patient details");
        }
      });
  }, [conv?.id, conv?.patient_id]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!selectedId) return;
    setCtx(null);
    setFreshIds(new Set());
    setUnread((u) => (u[selectedId] ? { ...u, [selectedId]: 0 } : u));
    void loadConvSnapshot(selectedId).catch(() => {});
  }, [selectedId, loadConvSnapshot]);
  useEffect(loadCtx, [loadCtx]);

  function selectConv(id: string) {
    setSelectedId(id);
    setMobileShowChat(true);
  }

  // ---- calls across all conversations
  const allCalls: Call[] = Object.values(state).flatMap((cs) => Object.values(cs.calls));
  const incoming = allCalls.filter((x) => x.status === "ringing" && x.callee.id === me?.id).sort((a, b) => a.created_at.localeCompare(b.created_at));
  const myCall =
    allCalls
      .filter((x) => !TERMINAL_CALL.has(x.status) && (x.caller.id === me?.id || (x.callee.id === me?.id && x.status !== "ringing")))
      .sort((a, b) => b.created_at.localeCompare(a.created_at))[0] ?? null;
  const iAmCaller = !!myCall && myCall.caller.id === me?.id;
  const shouldJoin = !!myCall && (iAmCaller || LIVE.includes(myCall.status));
  const media = useCallMedia(myCall, shouldJoin, { meId: me?.id ?? null, onCall: (x) => store.upsertCall(x) });
  const callConvState = useConv(store, myCall?.conversation_id ?? null);
  const segments = useMemo(() => sortedSegments(callConvState, myCall?.id), [callConvState, myCall?.id]);
  const incomingCue = useIncomingCue(callConvState?.cues ?? [], myCall?.id, me?.id ?? "");
  const callPanelData = useCallPanelData({
    conv: convs?.find((x) => x.id === myCall?.conversation_id) ?? null,
    convState: myCall ? callConvState : null,
    callId: myCall && LIVE.includes(myCall.status) ? myCall.id : null,
    reloadKey: panelReload,
    onSuggestion: (s) => store.upsertSuggestion(s),
    onInsights: (x) => store.setInsights(x),
    onSuggestions: (id, xs) => store.setSuggestions(id, xs),
  });

  useEffect(() => {
    if (!myCall || !LIVE.includes(myCall.status)) return;
    void api
      .transcript(myCall.id)
      .then((tr) => store.setSegments(myCall.conversation_id, tr.segments))
      .catch(() => {});
  }, [myCall?.id, myCall?.status === "active"]); // eslint-disable-line react-hooks/exhaustive-deps

  async function accept(call: Call) {
    setCallError(null);
    setCallBusy(true);
    media.unlockAudio();
    selectConv(call.conversation_id);
    try {
      store.upsertCall(await acceptRinging(call));
    } catch (e) {
      setCallError({ id: call.id, message: e instanceof Error ? e.message : "Couldn’t answer. Try again." });
      toast({
        title: "Couldn't answer",
        description: e instanceof ApiError && e.status === 409 ? "The call stopped ringing (cancelled or answered elsewhere)." : e instanceof Error ? e.message : undefined,
        tone: "danger",
      });
      await api.call(call.id).then((updated) => store.upsertCall(updated)).catch(() => {});
    } finally {
      setCallBusy(false);
    }
  }
  async function decline(call: Call) {
    setCallError(null);
    setCallBusy(true);
    try {
      store.upsertCall(await api.declineCall(call.id, call.version));
    } catch (err) {
      setCallError({ id: call.id, message: err instanceof Error ? err.message : "Couldn’t decline. Try again." });
      await api.call(call.id).then((updated) => store.upsertCall(updated)).catch(() => {});
    } finally {
      setCallBusy(false);
    }
  }
  async function callBack(target: Conversation | null = conv) {
    if (!target) return;
    setCallError(null);
    setCallBusy(true);
    media.unlockAudio();
    try {
      const call = await api.startCall(target.id, null);
      store.upsertCall(call);
      if (call.status === "missed")
        toast({
          title: `${personName(target.patient.display_name)} isn't available`,
          description: `${endReasonLabel(call.end_reason) || "Not reachable"}. Leave a message instead.`,
        });
    } catch (e) {
      toast({ title: "Couldn't start the call", description: e instanceof Error ? e.message : undefined, tone: "danger" });
    } finally {
      setCallBusy(false);
    }
  }
  async function finishCall(call: Call, action: "end" | "cancel") {
    setCallError(null);
    setCallBusy(true);
    try {
      const updated = action === "end" ? await api.endCall(call.id) : await api.cancelCall(call.id);
      media.leave();
      store.upsertCall(updated);
    } catch (err) {
      setCallError({ id: call.id, message: err instanceof Error ? err.message : "Couldn’t finish the call. Try again." });
    } finally {
      setCallBusy(false);
    }
  }

  // Escape closes the Kiro sheet (below xl).
  useEffect(() => {
    if (!sheetOpen) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setSheetOpen(false);
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [sheetOpen]);

  if (sessionError || loadErr)
    return (
      <main className="mx-auto max-w-md p-6">
        <Notice tone="danger" title="Something went wrong">
          {sessionError || loadErr}
        </Notice>
      </main>
    );
  if (!me || !convs)
    return (
      <main className="flex h-dvh bg-bg" aria-busy="true">
        <div className="hidden w-[300px] flex-col gap-3 border-r border-line p-5 md:flex">
          <Skeleton className="h-6 w-20" />
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="h-12 rounded-xl" />
          ))}
        </div>
        <div className="flex flex-1 items-center justify-center">
          <KiroAvatar size={40} state="thinking" label="Loading" />
        </div>
      </main>
    );

  // The authorized inbox counts also cover alerts raised before this device signed in.
  const urgentByConversation = convs.map((cv) => {
    const alerts = Object.values(state[cv.id]?.alerts ?? {}).filter((a) => a.severity === "urgent" && a.status === "open");
    return { id: cv.id, alerts, count: Math.max(cv.urgent_alerts, alerts.length) };
  });
  const liveUrgent = urgentByConversation.flatMap((item) => item.alerts)
    .sort((a, b) => b.created_at.localeCompare(a.created_at))[0];
  const urgentConversation = liveUrgent?.conversation_id ?? urgentByConversation.find((item) => item.count)?.id;
  const urgentCount = urgentByConversation.reduce((sum, item) => sum + item.count, 0);
  const messages = sortedMessages(c);
  const suggestions = sortedSuggestions(c);
  const pendingCount = suggestions.filter((s) => s.status === "pending").length;
  const openCallbacks = Object.values(c.callbacks).filter((x) => x.status === "open");
  const callHere = !!myCall && myCall.conversation_id === selectedId;
  const replyDraft = openReplyDraft(c);
  const hasPatientMsg = messages.some((m) => m.sender_role === "patient" && m.origin === "human");
  const patientName = conv ? personName(conv.patient.display_name) : "";
  const down = streamStatus === "reconnecting" || streamStatus === "unauthenticated";

  const panel = conv && (
    <KiroPanel
      conv={conv}
      tab={tab}
      onTab={setTab}
      suggestions={suggestions}
      freshIds={freshIds}
      onSuggestion={(s) => store.upsertSuggestion(s)}
      insights={c.insights}
      insightsLoading={insightsLoading}
      alerts={c.alerts}
      checkins={c.checkins}
      ctx={ctx?.patient_id === conv.patient_id ? ctx : null}
      ctxErr={ctxErr}
      reloadCtx={loadCtx}
      reminders={Object.values(c.reminders)}
      onCallBack={() => void callBack(conv)}
      onClose={sheetOpen ? () => setSheetOpen(false) : undefined}
    />
  );

  return (
    <div className="flex h-dvh overflow-hidden bg-bg">
      {/* ---------------------------------------------------------------- inbox */}
      <aside
        aria-label="Inbox"
        className={cx("min-h-0 w-full shrink-0 flex-col border-r border-line bg-bg md:flex md:w-[300px]", mobileShowChat ? "hidden" : "flex")}
      >
        <div className="flex h-14 shrink-0 items-center gap-2 px-5">
          <KiroLogo size={24} />
          <div className="ml-auto flex items-center gap-2">
            {down ? (
              <span className="inline-flex items-center gap-1.5 rounded-full bg-warn-soft px-2.5 py-1 text-[12px] font-medium text-warn" role="status" data-testid="stream-status" data-status={streamStatus}>
                <WifiOff aria-hidden className="size-3.5" /> Reconnecting…
              </span>
            ) : (
              <span className="sr-only" role="status" data-testid="stream-status" data-status={streamStatus}>
                {streamStatus === "open" ? "Connected" : "Connecting"}
              </span>
            )}
            <button
              type="button"
              onClick={() => setVoiceOpen(true)}
              data-testid="staff-clone-voice-btn"
              title="Clone your voice for live call translation"
              className={cx(
                "inline-flex h-8 items-center gap-1.5 rounded-full border px-2.5 text-[12px] font-medium transition-colors",
                hasVoice
                  ? "border-success/30 bg-success-soft text-success hover:opacity-90"
                  : "border-line-strong bg-surface text-ink hover:bg-sunken",
              )}
            >
              {hasVoice ? <Check aria-hidden className="size-3.5" /> : <Mic aria-hidden className="size-3.5" />}
              <span>{hasVoice ? "My voice" : "Clone voice"}</span>
            </button>
            <SettingsMenu me={me} onSignOut={() => void signOut()} />
          </div>
          <MyVoiceDialog open={voiceOpen} onClose={() => setVoiceOpen(false)} onChanged={setHasVoice} />
        </div>
        <div className="flex items-baseline gap-2 px-5 pt-3 pb-2">
          <h1 className="text-title font-semibold tracking-tight text-ink">Inbox</h1>
          <span className="nums text-caption text-muted">{convs.length}</span>
        </div>
        <nav aria-label="Conversations" className="scroll-quiet min-h-0 flex-1 overflow-y-auto pb-4">
          <Inbox convs={convs} state={state} selectedId={selectedId} unread={unread} onSelect={selectConv} />
        </nav>
      </aside>

      {/* ---------------------------------------------------------------- conversation */}
      <main className={cx("min-h-0 min-w-0 flex-1 flex-col bg-surface md:flex", mobileShowChat ? "flex" : "hidden")}>
        {urgentConversation && (
          <UrgentAlertBanner
            count={urgentCount}
            alert={liveUrgent}
            patientName={convName(urgentConversation)}
            onOpen={() => {
              selectConv(urgentConversation);
              setTab("wellbeing");
              if (window.matchMedia("(min-width: 1280px)").matches) {
                requestAnimationFrame(() => document.getElementById("kiro-panel-tab-wellbeing")?.focus());
              } else {
                setSheetOpen(true);
              }
            }}
            onCallBack={() => {
              selectConv(urgentConversation);
              void callBack(convs.find((x) => x.id === urgentConversation) ?? null);
            }}
          />
        )}
        {conv ? (
          <>
            <header className="flex h-14 shrink-0 items-center gap-3 border-b border-line px-3 sm:px-5">
              <IconButton label="Back to inbox" size="sm" className="md:hidden" onClick={() => setMobileShowChat(false)}>
                <ArrowLeft aria-hidden />
              </IconButton>
              <Avatar name={patientName} size="sm" />
              <div className="min-w-0">
                <h2 className="truncate text-[15px] font-semibold text-ink" data-testid="chat-patient-name">
                  {patientName}
                </h2>
                <p className="truncate text-[12px] text-muted">{languageName(conv.patient_language)}</p>
              </div>
              <div className="ml-auto flex items-center gap-2">
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => void callBack(conv)}
                  loading={callBusy && !myCall}
                  disabled={!!myCall}
                  icon={<PhoneOutgoing aria-hidden />}
                  data-testid="call-back"
                >
                  Call
                </Button>
                <button
                  type="button"
                  onClick={() => setSheetOpen(true)}
                  className="relative inline-flex h-9 items-center gap-2 rounded-full border border-line-strong bg-surface pr-3.5 pl-1.5 text-sm font-medium text-ink shadow-card hover:bg-sunken xl:hidden"
                  aria-label={pendingCount ? `Open Kiro, ${pendingCount} suggestion waiting` : "Open Kiro"}
                  data-testid="open-kiro"
                >
                  <KiroAvatar size={24} />
                  Kiro
                  {pendingCount > 0 && <span className="nums inline-flex h-[18px] min-w-[18px] items-center justify-center rounded-full bg-ink px-1 text-[11px] font-semibold text-bg">{pendingCount}</span>}
                </button>
              </div>
            </header>

            {openCallbacks.length > 0 && (
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-line bg-warn-soft/50 px-4 py-2 text-sm sm:px-6" data-testid="callbacks">
                <PhoneCall aria-hidden className="size-4 text-warn" />
                <span className="min-w-0 flex-1 truncate text-ink-2">
                  <span className="font-medium text-ink">Asked for a call back</span> · {agoShort(openCallbacks[0].created_at)}
                  {openCallbacks[0].note && <> · “{openCallbacks[0].note}”</>}
                </span>
                <Button size="xs" variant="secondary" disabled={!!myCall} onClick={() => void callBack(conv)} icon={<PhoneOutgoing aria-hidden />}>
                  Call back
                </Button>
                <Button
                  size="xs"
                  variant="ghost"
                  icon={<Check aria-hidden />}
                  onClick={() => openCallbacks.forEach((cb) => void api.completeCallback(cb.id).then((x) => store.upsertCallback(x)).then(scheduleConvRefresh))}
                >
                  Done
                </Button>
              </div>
            )}

            <div className="flex min-h-0 flex-1 flex-col">
              <Timeline messages={messages} myId={me.id} c={c} patientName={patientName} />
              <StaffComposer
                convId={conv.id}
                patientName={patientName}
                patientLanguage={conv.patient_language}
                draft={replyDraft}
                canSuggest={hasPatientMsg}
                onDraft={(d) => store.upsertDraft(d)}
                onSent={(m) => store.upsertMessage(m)}
              />
            </div>
          </>
        ) : (
          <EmptyState title="Choose a conversation">Pick a patient from the inbox.</EmptyState>
        )}
      </main>

      {/* ---------------------------------------------------------------- Kiro panel */}
      {conv && (
        <aside aria-label="Kiro" className="hidden min-h-0 w-[360px] shrink-0 flex-col border-l border-line bg-bg xl:flex">
          {!sheetOpen && panel}
        </aside>
      )}
      {conv && sheetOpen && (
        <div className="fixed inset-0 z-40 xl:hidden">
          <div className="anim-overlay absolute inset-0 bg-overlay" onMouseDown={() => setSheetOpen(false)} aria-hidden />
          <aside aria-label="Kiro" role="dialog" aria-modal="true" className="anim-sheet-left absolute inset-y-0 right-0 flex w-[min(400px,100vw)] flex-col bg-bg shadow-pop">
            {panel}
          </aside>
        </div>
      )}
      {/* close the sheet when the viewport grows to xl (the panel is docked there) */}
      <SheetAutoClose open={sheetOpen} onClose={() => setSheetOpen(false)} />

      {myCall ? (
        <LiveCall
          key={myCall.id}
          call={myCall}
          myId={me.id}
          media={media}
          segments={segments}
          incomingCue={incomingCue}
          busy={callBusy}
          elsewhere={!callHere}
          error={callError?.id === myCall.id ? callError.message : null}
          panelData={callPanelData}
          onEnd={() => void finishCall(myCall, "end")}
          onCancel={() => void finishCall(myCall, "cancel")}
          onCallUpdate={(x) => store.upsertCall(x)}
        />
      ) : incoming.length > 0 && (
        <IncomingCalls calls={incoming} busy={callBusy}
          error={incoming.some((c) => c.id === callError?.id) ? callError?.message : null}
          onAccept={accept} onDecline={decline} />
      )}
    </div>
  );
}

function SheetAutoClose({ open, onClose }: { open: boolean; onClose: () => void }) {
  useEffect(() => {
    if (!open) return;
    const mq = window.matchMedia("(min-width: 1280px)");
    const on = () => mq.matches && onClose();
    on();
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, [open, onClose]);
  return null;
}
