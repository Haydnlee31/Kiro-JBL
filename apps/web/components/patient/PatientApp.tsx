"use client";
// Patient home: one conversation with the care team, a big "Call nurse", Kiro Companion, and upcoming visits.
import { BellOff, BellRing, CalendarClock, Check, ChevronRight, Globe, LogOut, MapPin, Mic, Phone, SendHorizontal, Settings2, Sparkles, Stethoscope, UsersRound } from "lucide-react";
import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { CompanionHome, CompanionSession, Conversation, LanguageCapability, Message, PatientAppointmentView, Reminder, ServiceStatus } from "@kiro/contracts";
import { acceptRinging, api, ApiError, newId, request } from "@/lib/api";
import { useCallMedia } from "@/lib/call";
import { useEventStream } from "@/lib/events";
import { DEFAULT_TZ, appointmentKind, clinicTextLanguage, isZh } from "@/lib/format";
import { useSession } from "@/lib/session";
import { Store, TERMINAL_CALL, openCall, sessionTurns, sortedMessages, sortedSegments, useConv } from "@/lib/store";
import { FamilyChoices, FamilyStart, PatientFamilySettings } from "../family/PatientFamily";
import { familyApi, type VoiceCapabilities } from "@/lib/family";
import { useFamilyHome } from "@/lib/familyState";
import { MyVoiceDialog } from "../MyVoiceDialog";
import { KiroLogo } from "../brand/Logo";
import { useIncomingCue, useReportShown, useStickyScroll } from "../Captions";
import { Avatar, Button, Dialog, EmptyState, IconButton, Notice, Spinner, cx } from "../ui";
import { CallScreen } from "./CallScreen";
import { CheckinConfirm, CompanionEntry, CompanionOnboarding, CompanionScreen, CompanionSettings, NudgeBanner } from "./Companion";
import { PatientMessage, dateParts, dayLabel } from "./Messages";

type Sheet = null | "lang" | "plan" | "onboard" | "kiro-settings" | "checkin" | "settings" | "family";

export function PatientApp() {
  const { me, error: sessionError, signOut } = useSession("patient");
  const family = useFamilyHome(!!me);
  const [familyChoice, setFamilyChoice] = useState<string | null>(null);
  const [familyCaps, setFamilyCaps] = useState<VoiceCapabilities | null>(null);
  useEffect(() => {
    if (me) void familyApi.capabilities().then(setFamilyCaps).catch(() => setFamilyCaps(null));
  }, [me]);
  const store = useMemo(() => new Store(), []);
  const [conv, setConv] = useState<Conversation | null>(null);
  const [status, setStatus] = useState<ServiceStatus | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [lang, setLang] = useState<string>("en");
  const [appts, setAppts] = useState<PatientAppointmentView[]>([]);
  const [focusCallId, setFocusCallId] = useState<string | null>(null);
  const [callBusy, setCallBusy] = useState(false);
  const [callError, setCallError] = useState<string | null>(null);
  const [callbackState, setCallbackState] = useState<"idle" | "sending" | "sent" | "error">("idle");
  const [sheet, setSheet] = useState<Sheet>(null);
  const [voiceOpen, setVoiceOpen] = useState(false);
  const [hasVoice, setHasVoice] = useState(false);
  useEffect(() => {
    void request<{ has_voice: boolean }>("GET", "/v1/me/voice")
      .then((v) => setHasVoice(!!v.has_voice))
      .catch(() => {});
  }, []);
  const [home, setHome] = useState<CompanionHome | null>(null);
  const [companionId, setCompanionId] = useState<string | null>(null);
  const [companionErr, setCompanionErr] = useState<string | null>(null);
  const composerRef = useRef<HTMLTextAreaElement>(null);
  const c = useConv(store, conv?.id);
  const zh = isZh(lang);
  const t = (en: string, cn: string) => (zh ? cn : en);

  const loadSnapshots = useCallback(
    async (convId: string) => {
      const [cv, msgs, calls, rems, cbs, ap] = await Promise.all([
        api.conversation(convId),
        api.messages(convId),
        api.calls(convId),
        api.reminders(convId),
        api.callbacks(convId),
        api.appointments(convId),
      ]);
      setConv(cv);
      store.setMessages(convId, msgs.items);
      calls.forEach((x) => store.upsertCall(x));
      rems.forEach((r) => store.upsertReminder(r));
      cbs.forEach((x) => store.upsertCallback(x));
      setAppts(ap);
      return cv;
    },
    [store],
  );

  const refreshHome = useCallback(() => {
    void api.companion().then(setHome).catch(() => setHome(null));
  }, []);
  const homeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const scheduleHome = useCallback(() => {
    if (homeTimer.current) clearTimeout(homeTimer.current);
    homeTimer.current = setTimeout(refreshHome, 300);
  }, [refreshHome]);

  const refreshAppointments = useCallback(() => {
    if (conv) void api.appointments(conv.id).then(setAppts).catch(() => {});
  }, [conv]);

  const { stream, status: streamStatus } = useEventStream(!!me, (m) => {
    if (m.kind === "event") {
      store.apply(m.event);
      const ty = m.event.type;
      if (ty === "message.created" || ty === "action.updated" || ty === "offer.updated") refreshAppointments();
      if (ty === "nudge.created" || ty === "checkin.updated" || ty === "companion.session.updated") scheduleHome();
      if (ty === "call.ringing") {
        const call = (m.event.payload as { call: { id: string; callee: { id: string } } }).call;
        if (call.callee.id === me?.id) setFocusCallId(call.id); // the nurse is calling back
      }
    } else if (conv && (m.kind === "resync" || m.kind === "reconnected")) {
      void loadSnapshots(conv.id).catch(() => {});
    }
  });

  // initial load
  useEffect(() => {
    if (!me) return;
    store.viewerLanguage = clinicTextLanguage(me.preferred_language);
    setLang(me.preferred_language);
    (async () => {
      try {
        const [convs, st] = await Promise.all([api.conversations(), api.status()]);
        setStatus(st);
        refreshHome();
        if (!convs.length) {
          setLoadError(isZh(me.preferred_language) ? "还没有为您设置诊所对话。" : "Your clinic hasn't set up your messages yet.");
          return;
        }
        // Read the cursor BEFORE the snapshot so nothing between them is missed (replays dedupe).
        const cursor = convs[0].last_sequence;
        const cv = await loadSnapshots(convs[0].id);
        stream.current?.track(cv.id, cursor);
        const open = openCall(store.conv(cv.id));
        if (open) setFocusCallId(open.id);
      } catch (e) {
        setLoadError(e instanceof Error ? e.message : "Could not load your messages.");
      }
    })();
  }, [me, store, loadSnapshots, stream, refreshHome]);

  // Nurse presence (derived server-side from heartbeats).
  useEffect(() => {
    if (!conv) return;
    const id = conv.id;
    const tmr = setInterval(() => void api.conversation(id).then(setConv).catch(() => {}), 20_000);
    return () => clearInterval(tmr);
  }, [conv?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const focusCall = focusCallId ? (c.calls[focusCallId] ?? null) : null;
  const callOpen = !!(focusCall && !TERMINAL_CALL.has(focusCall.status));
  useEffect(() => {
    if (!callOpen) return;
    setFamilyChoice(null);
    if (companionId) {
      setCompanionId(null);
      void api.endCompanion(companionId).catch(() => {});
    }
  }, [callOpen, companionId]);
  const iAmCaller = !!focusCall && focusCall.caller.id === me?.id;
  const shouldJoin =
    !!focusCall &&
    (iAmCaller
      ? ["ringing", "accepted", "active", "reconnecting"].includes(focusCall.status)
      : ["accepted", "active", "reconnecting"].includes(focusCall.status));
  const media = useCallMedia(focusCall, shouldJoin, { meId: me?.id, onCall: (x) => store.upsertCall(x) });
  const segments = useMemo(() => sortedSegments(c, focusCall?.id), [c, focusCall?.id]);
  const incomingCue = useIncomingCue(c.cues, focusCall?.id, me?.id ?? "");
  useReportShown(focusCall?.id, segments, me?.id ?? "", !!focusCall && ["active", "accepted", "reconnecting"].includes(focusCall.status));

  // Load the transcript snapshot once per live call (covers reconnects).
  useEffect(() => {
    if (!focusCall || !conv) return;
    if (!["accepted", "active", "reconnecting"].includes(focusCall.status)) return;
    void api
      .transcript(focusCall.id)
      .then((tr) => store.setSegments(conv.id, tr.segments))
      .catch(() => {});
  }, [focusCall?.id, focusCall?.status === "active", conv, store]); // eslint-disable-line react-hooks/exhaustive-deps

  // A cancelled call closes at once; an ended call shows "Call ended" briefly, then returns to messages.
  useEffect(() => {
    if (focusCall?.status === "cancelled" && iAmCaller) setFocusCallId(null);
    if (focusCall?.status !== "ended") return;
    const id = focusCall.id;
    const tmr = setTimeout(() => setFocusCallId((cur) => (cur === id ? null : cur)), 4000);
    return () => clearTimeout(tmr);
  }, [focusCall, iAmCaller]);

  const messages = useMemo(() => sortedMessages(c), [c]);
  const scrollRef = useStickyScroll<HTMLDivElement>(messages.length + Object.keys(c.offers ?? {}).length);
  const reminders = Object.values(c.reminders).filter((r) => r.status !== "draft");
  const activeReminders = reminders.filter((r) => r.status === "approved");
  const openCallbacks = Object.values(c.callbacks).filter((x) => x.status === "open");
  const langCap: LanguageCapability | undefined = status?.languages.find((l) => l.code === lang);
  const callLanguage = focusCall?.patient_language ?? lang;
  const captionsAllowed = status?.languages.find((l) => l.code === callLanguage)?.status !== "unavailable";

  async function startCall() {
    if (!conv) return;
    setCallBusy(true);
    setCallError(null);
    setCallbackState("idle");
    media.unlockAudio();
    try {
      const call = await api.startCall(conv.id, lang);
      store.upsertCall(call);
      setFocusCallId(call.id);
    } catch (e) {
      if (e instanceof ApiError && e.code === "call_already_open" && typeof e.details.call_id === "string") {
        const existing = await api.call(e.details.call_id);
        store.upsertCall(existing);
        setFocusCallId(existing.id);
      } else setCallError(t("The call couldn't start. Please try again.", "无法拨打，请再试一次。"));
    } finally {
      setCallBusy(false);
    }
  }

  async function run(fn: () => Promise<unknown>) {
    setCallBusy(true);
    try {
      const r = await fn();
      if (r && typeof r === "object" && "status" in r && "conversation_id" in r) store.upsertCall(r as never);
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && focusCall) store.upsertCall(await api.call(focusCall.id));
    } finally {
      setCallBusy(false);
    }
  }

  const companionSession: CompanionSession | null = companionId ? (c.companionSessions[companionId] ?? null) : null;
  const companionTurns = sessionTurns(c, companionId);
  const earlierSession = !companionId ? home?.active_session : null;
  const earlierName = earlierSession?.family_agent_id
    ? family.home?.agents.find((agent) => agent.id === earlierSession.family_agent_id)?.name ?? t("family companion", "家属助手")
    : "Kiro";
  async function finishEarlierChat() {
    if (!earlierSession) return;
    try {
      await api.endCompanion(earlierSession.id);
      setHome(await api.companion());
      setCompanionErr(null);
    } catch {
      setCompanionErr(t("Could not end the earlier chat. Please try again.", "无法结束上次对话，请重试。"));
    }
  }
  const selectedAgent = family.home?.agents.find((agent) => agent.id === familyChoice && agent.enabled);
  const selectedLink = family.home?.links.find((link) => link.id === selectedAgent?.link_id && link.status === "active");
  const sessionAgent = family.home?.agents.find((agent) => agent.id === companionSession?.family_agent_id && agent.enabled);
  const sessionLink = family.home?.links.find((link) => link.id === companionSession?.family_link_id && link.status === "active");

  // Restore only the requested session when reconnecting or when family permissions change.
  useEffect(() => {
    if (!companionId || !conv) return;
    let current = true;
    void api.companionSession(companionId).then((detail) => {
      if (!current || detail.session.id !== companionId) return;
      store.upsertCompanionSession(conv.id, detail.session);
      detail.turns.forEach((turn) => store.upsertCompanionTurn(conv.id, turn));
    }).catch((e) => {
      if (current && e instanceof ApiError && e.status === 404) setCompanionId(null);
    });
    return () => { current = false; };
  }, [companionId, conv?.id, streamStatus, family.revision, store]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!companionSession?.family_agent_id || !family.home || !companionId) return;
    if (!sessionAgent || !sessionLink) {
      setCompanionId(null);
      setCompanionErr(t("This family companion is no longer available.", "此家属助手已停用。"));
    }
  }, [companionId, companionSession?.family_agent_id, family.home, sessionAgent, sessionLink]); // eslint-disable-line react-hooks/exhaustive-deps
  const todayCheckin = home?.today ? (c.checkins[home.today.id] ?? home.today) : null;
  const pendingNudge = home?.profile.enabled ? (home.nudges.find((n) => !n.opened_at && !n.dismissed_at) ?? null) : null;

  async function beginCompanion(h: CompanionHome) {
    if (!conv) return;
    const d = await api.startCompanion(h.voice.available ? "voice" : "text");
    store.upsertCompanionSession(conv.id, d.session);
    d.turns.forEach((x) => store.upsertCompanionTurn(conv.id, x));
    setCompanionId(d.session.id);
  }

  async function openCompanion() {
    setCompanionErr(null);
    if (!home) return;
    if (!home.profile.enabled) return setSheet("onboard");
    try {
      await beginCompanion(home);
    } catch {
      setCompanionErr(t("Kiro couldn't start. Please try again.", "Kiro 暂时无法开始，请再试一次。"));
    }
  }

  async function callNurseFromCompanion() {
    const leaving = companionId;
    setCompanionId(null);
    const ringing = startCall();
    if (leaving && conv) {
      void api.endCompanion(leaving).then((s) => store.upsertCompanionSession(conv.id, s))
        .catch(() => {}).finally(refreshHome);
    }
    await ringing;
  }

  if (sessionError || loadError)
    return (
      <main className="mx-auto max-w-md p-6">
        <Notice tone="danger" title={t("Something went wrong", "出了点问题")}>
          {sessionError || loadError}
        </Notice>
      </main>
    );
  if (!me || !conv)
    return (
      <main className="flex min-h-dvh items-center justify-center bg-bg">
        <Spinner label="Loading" />
      </main>
    );

  const nurse = conv.assigned_staff;
  const now = Date.now();
  const upcoming = appts.filter((a) => a.status === "confirmed" && new Date(a.starts_at).getTime() > now).sort((a, b) => a.starts_at.localeCompare(b.starts_at));
  const nextAppt = upcoming[0];

  return (
    <div className="mx-auto flex h-dvh max-w-xl flex-col bg-bg sm:border-x sm:border-line" lang={zh ? "zh" : "en"}>
      {/* Header: who you're talking to */}
      <header className="safe-top shrink-0 border-b border-line bg-surface">
        <div className="flex items-center gap-3 px-4 py-3">
          <Avatar name={nurse.display_name} size="md" className="size-12! text-base!" />
          <div className="min-w-0 flex-1">
            <h1 className="truncate text-[20px] font-semibold leading-tight text-ink" data-testid="nurse-name">
              {nurse.display_name}
            </h1>
            <p className="flex items-center gap-1.5 truncate text-[15px] text-muted" data-testid="nurse-presence" data-online={conv.staff_online}>
              <span aria-hidden className={cx("size-2 shrink-0 rounded-full", conv.staff_online ? "bg-success" : "bg-faint")} />
              <span>{conv.staff_online ? t("Online", "在线") : t("Away", "不在线")}</span>
              <span aria-hidden>·</span>
              <span className="truncate">{conv.clinic_name}</span>
            </p>
          </div>
          <button
            type="button"
            onClick={() => setSheet("lang")}
            className="inline-flex h-12 min-w-12 items-center justify-center gap-1.5 rounded-full border border-line-strong px-3 text-[16px] font-medium text-ink hover:bg-sunken"
            aria-label={t(`Language: ${langCap?.label ?? lang}. Change`, `语言：${langCap?.native_label ?? lang}。更改`)}
            data-testid="language-button"
          >
            <Globe aria-hidden className="hidden size-[18px] min-[400px]:block" />
            {shortLang(langCap, lang)}
          </button>
          <IconButton size="lg" label={t("Settings", "设置")} onClick={() => setSheet("settings")} data-testid="patient-settings">
            <Settings2 aria-hidden />
          </IconButton>
        </div>
        {streamStatus === "reconnecting" && (
          <p className="border-t border-line bg-sunken px-4 py-1.5 text-[15px] text-ink-2" role="status">
            {t("Reconnecting…", "正在重新连接…")}
          </p>
        )}
      </header>

      {/* Actions: always in view */}
      <div className="shrink-0 border-b border-line bg-bg px-4 pt-3 pb-3">
        <div className="flex flex-col gap-2.5">
          <Button
            size="xl"
            variant="primary"
            className="h-16 w-full text-[20px]"
            onClick={() => void startCall()}
            loading={callBusy && !focusCall}
            disabled={callOpen}
            icon={<Phone aria-hidden className="size-6!" />}
            data-testid="call-nurse"
          >
            {zh ? (
              <span>
                呼叫护士 <span className="text-[17px] font-normal opacity-75">· Call nurse</span>
              </span>
            ) : (
              "Call nurse"
            )}
          </Button>
          {!conv.staff_online && (
            <p className="text-center text-[15px] text-muted">{t("Your nurse is away. You can still leave a message.", "护士暂时不在线，您仍可以留言。")}</p>
          )}
          {openCallbacks.length > 0 && (
            <p className="text-center text-[15px] text-ink-2" role="status">
              {t("Call back requested. Your nurse will call when they can.", "已请护士回电，护士有空时会打给您。")}
            </p>
          )}
          {callError && <Notice tone="danger">{callError}</Notice>}
          {pendingNudge && !companionId && (
            <NudgeBanner
              nudge={pendingNudge}
              zh={zh}
              onOpen={() => void api.nudgeAction(pendingNudge.id, "open").finally(() => void openCompanion())}
              onDismiss={() => void api.nudgeAction(pendingNudge.id, "dismiss").finally(refreshHome)}
            />
          )}
          <div className={cx("grid gap-2.5", home?.available ? "grid-cols-2" : "grid-cols-1")}>
            <PlanRow next={nextAppt} reminders={activeReminders.length} zh={zh} lang={lang} onOpen={() => setSheet("plan")} />
            {home?.available && <CompanionEntry home={home} language={lang} zh={zh} onOpen={() => void openCompanion()} onCheckin={() => setSheet("checkin")} />}
          </div>
          <button
            type="button"
            onClick={() => setVoiceOpen(true)}
            data-testid="patient-clone-voice-card"
            className="flex min-h-[64px] w-full items-center gap-3 rounded-2xl border border-line bg-surface px-3.5 py-2.5 text-left shadow-card transition-colors hover:border-line-strong hover:bg-sunken/60"
          >
            <span
              className={cx(
                "flex size-10 shrink-0 items-center justify-center rounded-full",
                hasVoice ? "bg-success-soft text-success" : "bg-dawn-soft text-ink",
              )}
            >
              {hasVoice ? <Check aria-hidden className="size-5" /> : <Mic aria-hidden className="size-5" />}
            </span>
            <span className="min-w-0 flex-1">
              <span className="block text-[16px] font-medium text-ink">
                {hasVoice ? t("My voice · Active", "我的声音 · 已启用") : t("Clone my voice", "克隆我的声音")}
              </span>
              <span className="block truncate text-[14px] text-muted">
                {hasVoice
                  ? t("Tap to preview in English, Mandarin or Malay", "点击试听英文、中文或马来文翻译效果")
                  : t("Let your nurse hear translations in your voice", "让护士听到用您自己声音朗读的翻译")}
              </span>
            </span>
            <ChevronRight aria-hidden className="size-5 shrink-0 text-faint" />
          </button>
          {earlierSession && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-sunken px-3 py-1">
              <p className="text-[16px]">{t(`Your chat with ${earlierName} is still open.`, `您与${earlierName}的对话仍在进行。`)}</p>
              <Button size="lg" variant="ghost" onClick={() => void finishEarlierChat()}>{t("End earlier chat", "结束上次对话")}</Button>
            </div>
          )}
          <FamilyChoices home={family.home} t={t} onSelect={setFamilyChoice} />
          {companionErr && <p className="text-[15px] text-danger">{companionErr}</p>}
        </div>
      </div>

      <div ref={scrollRef} className="scroll-quiet min-h-0 flex-1 overflow-y-auto" data-testid="chat" tabIndex={0} aria-label={t("Messages", "消息")} role="region">
        {/* Conversation */}
        <section className="px-3 pt-3 pb-4">
          {messages.length === 0 ? (
            <EmptyState size="sm" title={t("No messages yet", "还没有消息")}>
              {t("Write to your nurse below.", "在下面给护士写消息。")}
            </EmptyState>
          ) : (
            <ol className="flex flex-col gap-3">
              {messages.map((m, i) => {
                const prev = messages[i - 1];
                const day = dayLabel(m.created_at, zh);
                const showDay = !prev || dayLabel(prev.created_at, zh) !== day;
                return (
                  <Fragment key={m.id}>
                    {showDay && (
                      <li className="flex justify-center pt-2" aria-hidden>
                        <span className="text-[14px] font-medium text-muted">{day}</span>
                      </li>
                    )}
                    <PatientMessage m={m} myId={me.id} zh={zh} offer={m.offer ? (c.offers?.[m.offer.id] ?? m.offer) : null} />
                  </Fragment>
                );
              })}
            </ol>
          )}
        </section>
      </div>

      <Composer convId={conv.id} zh={zh} inputRef={composerRef} onSent={(m) => store.upsertMessage(m)} />

      {focusCall && (
        <CallScreen
          call={focusCall}
          myId={me.id}
          zh={zh}
          lang={clinicTextLanguage(callLanguage)}
          clinicName={conv.clinic_name}
          media={media}
          segments={segments}
          incomingCue={incomingCue}
          captionsAllowed={captionsAllowed}
          callbackState={callbackState}
          busy={callBusy}
          onCancel={() => void run(() => api.cancelCall(focusCall.id))}
          onEnd={() => {
            media.leave();
            void run(() => api.endCall(focusCall.id));
          }}
          onAccept={() => {
            media.unlockAudio();
            void run(() => acceptRinging(focusCall));
          }}
          onDecline={() => void run(() => api.declineCall(focusCall.id, focusCall.version))}
          onClose={() => {
            setFocusCallId(null);
            setCallbackState("idle");
          }}
          onLeaveMessage={() => {
            setFocusCallId(null);
            setCallbackState("idle");
            setTimeout(() => composerRef.current?.focus(), 50);
          }}
          onRequestCallback={async () => {
            setCallbackState("sending");
            try {
              const cb = await api.requestCallback(conv.id, "callback", focusCall.id);
              store.upsertCallback(cb);
              setCallbackState("sent");
            } catch {
              setCallbackState("error");
            }
          }}
          onConsent={async (v) => {
            const updated = await api.consent(focusCall.id, v);
            store.upsertCall(updated);
          }}
        />
      )}

      {!callOpen && selectedAgent && selectedLink && (
        <FamilyStart
          agent={selectedAgent} link={selectedLink} caps={familyCaps} language={lang} t={t}
          onClose={() => setFamilyChoice(null)}
          onChanged={() => family.refresh()}
          onCallNurse={() => {
            setFamilyChoice(null);
            void startCall();
          }}
          onStart={(detail) => {
            store.upsertCompanionSession(conv.id, detail.session);
            detail.turns.forEach((turn) => store.upsertCompanionTurn(conv.id, turn));
            setFamilyChoice(null);
            setCompanionId(detail.session.id);
          }}
        />
      )}
      <PatientFamilySettings
        home={family.home} error={family.error} open={sheet === "family"} t={t} zh={zh}
        onClose={() => setSheet(null)} refresh={() => family.refresh()}
      />
      {!callOpen && companionSession && home && (!companionSession.family_agent_id || (sessionAgent && sessionLink)) && (
        <CompanionScreen
          key={companionSession.id}
          session={companionSession}
          familyAgent={sessionAgent}
          familyLink={sessionLink}
          refreshFamily={() => family.refresh()}
          turns={companionTurns}
          home={home}
          checkin={todayCheckin}
          zh={zh}
          nurseName={nurse.display_name}
          onCallNurse={() => void callNurseFromCompanion()}
          onClosed={() => {
            setCompanionId(null);
            refreshHome();
          }}
          onLocalTurns={(ts, s) => {
            ts.forEach((x) => store.upsertCompanionTurn(conv.id, x));
            store.upsertCompanionSession(conv.id, s);
          }}
        />
      )}
      {home && (
        <>
          <CompanionOnboarding
            open={sheet === "onboard"}
            zh={zh}
            home={home}
            onClose={() => setSheet(null)}
            onEnabled={() => {
              setSheet(null);
              void api
                .companion()
                .then((h) => {
                  setHome(h);
                  return beginCompanion(h);
                })
                .catch(() => setCompanionErr(t("Kiro couldn't start. Please try again.", "Kiro 暂时无法开始，请再试一次。")));
            }}
          />
          <CompanionSettings open={sheet === "kiro-settings"} zh={zh} home={home} onClose={() => setSheet(null)} onChanged={refreshHome} />
          <Dialog open={sheet === "checkin" && !!todayCheckin} onClose={() => setSheet(null)} title={t("Today's check-in", "今天的问候")}>
            {todayCheckin && (
              <CheckinConfirm
                checkin={todayCheckin}
                zh={zh}
                onDone={(x) => {
                  store.upsertCheckin(conv.id, x);
                  setSheet(null);
                  refreshHome();
                }}
              />
            )}
          </Dialog>
        </>
      )}

      <Dialog open={sheet === "settings"} onClose={() => setSheet(null)} title={t("Settings", "设置")}>
        <div className="flex flex-col gap-2">
          <SettingsRow icon={<Globe aria-hidden />} label={t("Language", "语言")} value={langCap?.native_label ?? lang} onClick={() => setSheet("lang")} />
          <SettingsRow icon={<Sparkles aria-hidden />} label={t("My voice (translation)", "我的声音（实时翻译）")} onClick={() => { setSheet(null); setVoiceOpen(true); }} testId="patient-my-voice" />
          {home?.available && home.profile.enabled && (
            <SettingsRow icon={<Sparkles aria-hidden />} label={t("Kiro settings", "Kiro 设置")} onClick={() => setSheet("kiro-settings")} testId="kiro-settings" />
          )}
          <SettingsRow icon={<UsersRound aria-hidden />} label={t("Family sharing","家属分享")} onClick={()=>setSheet("family")} testId="family-settings" />
          <SettingsRow icon={<LogOut aria-hidden />} label={t("Sign out", "退出登录")} onClick={() => void signOut()} testId="sign-out" />
          <div className="mt-4 flex justify-center text-muted">
            <KiroLogo size={22} tone="mono" />
          </div>
        </div>
      </Dialog>
      <MyVoiceDialog open={voiceOpen} onClose={() => setVoiceOpen(false)} zh={zh} onChanged={setHasVoice} />

      <LanguageSheet
        open={sheet === "lang"}
        onClose={() => setSheet(null)}
        languages={status?.languages ?? []}
        value={lang}
        onChange={async (code) => {
          const m = await api.setPreferredLanguage(code);
          store.viewerLanguage = clinicTextLanguage(m.preferred_language);
          setLang(m.preferred_language);
          // Reload patient-language translations and the voice route for future sessions.
          await Promise.all([
            api.messages(conv.id).then((page) => store.setMessages(conv.id, page.items)).catch(() => {}),
            api.companion().then(setHome).catch(() => setHome(null)),
          ]);
          setSheet(null);
        }}
        zh={zh}
      />
      <Dialog open={sheet === "plan"} onClose={() => setSheet(null)} title={t("Visits and reminders", "预约和提醒")}>
        <Plan
          appts={appts}
          reminders={reminders}
          lang={lang}
          onStop={async (id) => {
            const r = await api.stopReminder(id);
            store.upsertReminder(r);
          }}
        />
      </Dialog>
    </div>
  );
}

function shortLang(cap: LanguageCapability | undefined, code: string) {
  if (code === "zh") return "中文";
  if (code === "en") return "EN";
  return cap?.native_label?.split(" / ").pop() ?? code;
}

function SettingsRow({ icon, label, value, onClick, testId }: { icon: React.ReactNode; label: string; value?: string; onClick: () => void; testId?: string }) {
  return (
    <button
      type="button"
      onClick={onClick}
      data-testid={testId}
      className="flex min-h-14 items-center gap-3 rounded-xl px-3 text-left text-[18px] text-ink hover:bg-sunken"
    >
      <span className="text-ink-2 [&_svg]:size-5">{icon}</span>
      <span className="flex-1 font-medium">{label}</span>
      {value && <span className="text-[16px] text-muted">{value}</span>}
      <ChevronRight aria-hidden className="size-5 text-muted" />
    </button>
  );
}

function PlanRow({ next, reminders, zh, lang, onOpen }: { next?: PatientAppointmentView; reminders: number; zh: boolean; lang: string; onOpen: () => void }) {
  const t = (en: string, cn: string) => (zh ? cn : en);
  const when = next ? dateParts(next.starts_at, next.timezone || DEFAULT_TZ, isZh(lang)) : null;
  return (
    <button
      type="button"
      onClick={onOpen}
      data-testid="open-appointments"
      className="flex min-h-[72px] min-w-0 items-center gap-3 rounded-2xl border border-line bg-surface px-3 py-2.5 text-left shadow-card transition-colors hover:border-line-strong"
    >
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-1.5 text-[14px] leading-tight text-muted">
          <CalendarClock aria-hidden className="size-4" />
          {t("Next visit", "下次就诊")}
        </span>
        {when ? (
          <span className="mt-1 block leading-tight nums">
            <span className="block text-[17px] font-semibold text-ink">
              {when.dateShort} <span className="font-medium text-ink-2">{when.weekdayShort}</span>
            </span>
            <span className="block text-[16px] font-medium text-ink-2">{when.time}</span>
          </span>
        ) : (
          <span className="mt-0.5 block text-[16px] font-semibold text-ink">{t("None booked", "暂无预约")}</span>
        )}
        {reminders > 0 && (
          <span className="sr-only" data-testid="open-reminders">
            {t(`${reminders} reminders on`, `${reminders} 个提醒已开启`)}
          </span>
        )}
      </span>
    </button>
  );
}

function Composer({
  convId,
  zh,
  inputRef,
  onSent,
}: {
  convId: string;
  zh: boolean;
  inputRef: React.RefObject<HTMLTextAreaElement | null>;
  onSent: (m: Message) => void;
}) {
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const pendingId = useRef<string | null>(null);
  async function send() {
    const body = text.trim();
    if (!body || sending) return;
    setSending(true);
    setErr(null);
    pendingId.current ??= newId(); // reused on retry so the server dedupes
    try {
      const m = await api.sendMessage(convId, body, null, pendingId.current);
      onSent(m);
      setText("");
      pendingId.current = null;
    } catch {
      setErr(zh ? "没有发送成功，请再试一次。" : "Not sent. Please try again.");
    } finally {
      setSending(false);
    }
  }
  return (
    <form
      className="safe-bottom shrink-0 border-t border-line bg-surface px-3 pt-3 pb-3"
      onSubmit={(e) => {
        e.preventDefault();
        void send();
      }}
    >
      {err && (
        <p className="mb-2 text-[15px] text-danger" role="alert">
          {err}
        </p>
      )}
      <div className="flex items-end gap-2">
        <label htmlFor="composer" className="sr-only">
          {zh ? "给护士的消息" : "Message to your nurse"}
        </label>
        <textarea
          id="composer"
          ref={inputRef}
          rows={1}
          value={text}
          data-testid="composer"
          onChange={(e) => {
            setText(e.target.value);
            pendingId.current = null;
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              void send();
            }
          }}
          placeholder={zh ? "给护士写消息…" : "Message your nurse…"}
          className="max-h-40 min-h-[52px] flex-1 resize-none rounded-[26px] border border-line-strong bg-bg px-4 py-3 text-[18px] leading-snug placeholder:text-muted focus:border-accent focus:bg-surface focus:outline-none"
        />
        <button
          type="submit"
          disabled={!text.trim() || sending}
          aria-label={zh ? "发送" : "Send"}
          data-testid="send"
          className="inline-flex size-[52px] shrink-0 items-center justify-center rounded-full bg-ink text-bg transition-opacity hover:bg-ink/85 disabled:opacity-30"
        >
          <SendHorizontal aria-hidden className="size-5" />
        </button>
      </div>
    </form>
  );
}

function LanguageSheet({
  open,
  onClose,
  languages,
  value,
  onChange,
  zh,
}: {
  open: boolean;
  onClose: () => void;
  languages: LanguageCapability[];
  value: string;
  onChange: (c: string) => Promise<void>;
  zh: boolean;
}) {
  const [saving, setSaving] = useState(false);
  const [failed, setFailed] = useState(false);
  async function choose(code: string) {
    setFailed(false);
    setSaving(true);
    try {
      await onChange(code);
    } catch {
      setFailed(true);
    } finally {
      setSaving(false);
    }
  }
  return (
    <Dialog open={open} onClose={onClose} title={zh ? "语言 · Language" : "Language"}>
      <fieldset disabled={saving}>
        <legend className="mb-3 text-[16px] text-ink-2">{zh ? "消息、字幕和翻译会用这个语言。" : "Messages, captions and translations use this language."}</legend>
        <ul className="flex flex-col gap-2" data-testid="language-list">
          {languages.map((l) => {
            const disabled = l.status === "unavailable";
            const selected = l.code === value;
            return (
              <li key={l.code}>
                <label
                  className={cx(
                    "flex min-h-14 items-center gap-3 rounded-xl border px-4 py-3",
                    selected ? "border-ink bg-sunken" : "border-line",
                    disabled ? "cursor-not-allowed opacity-60" : "cursor-pointer hover:bg-sunken",
                  )}
                >
                  <input
                    type="radio"
                    name="lang"
                    className="size-5 accent-[var(--color-ink)]"
                    checked={selected}
                    disabled={disabled}
                    onChange={() => void choose(l.code)}
                    data-testid={`lang-${l.code}`}
                  />
                  <span className="min-w-0 flex-1">
                    <span className="text-[18px] font-medium text-ink">{l.native_label}</span>
                    {l.native_label !== l.label && <span className="ml-2 text-[15px] text-muted">{l.label}</span>}
                  </span>
                  {disabled && <span className="text-[14px] text-muted">{zh ? "暂不可用" : "Unavailable"}</span>}
                  {l.status === "experimental" && <span className="text-[14px] text-muted">{zh ? "试用中" : "Experimental"}</span>}
                </label>
              </li>
            );
          })}
        </ul>
      </fieldset>
      {failed && <p role="alert" className="mt-3 text-danger">{zh ? "未能保存语言设置，请再试一次。" : "Couldn’t save your language. Please try again."}</p>}
    </Dialog>
  );
}

function Plan({ appts, reminders, lang, onStop }: { appts: PatientAppointmentView[]; reminders: Reminder[]; lang: string; onStop: (id: string) => Promise<void> }) {
  const zh = isZh(lang);
  const t = (en: string, cn: string) => (zh ? cn : en);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const now = Date.now();
  const list = [...appts].sort((a, b) => {
    const fa = new Date(a.starts_at).getTime() < now || a.status === "cancelled" ? 1 : 0;
    const fb = new Date(b.starts_at).getTime() < now || b.status === "cancelled" ? 1 : 0;
    return fa - fb || a.starts_at.localeCompare(b.starts_at);
  });
  return (
    <div className="flex flex-col gap-6">
      <section aria-labelledby="plan-visits">
        <h3 id="plan-visits" className="mb-2 text-[16px] font-semibold text-ink-2">
          {t("Visits", "就诊")}
        </h3>
        {!list.length ? (
          <p className="text-[17px] text-muted">{t("Nothing booked.", "暂无预约。")}</p>
        ) : (
          <ul className="flex flex-col gap-3" data-testid="appointments">
            {list.map((a) => {
              const p = dateParts(a.starts_at, a.timezone || DEFAULT_TZ, zh);
              const cancelled = a.status === "cancelled";
              const past = new Date(a.starts_at).getTime() < now;
              return (
                <li key={a.id} className={cx("rounded-2xl border border-line p-4", (cancelled || past) && "bg-sunken")}>
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <p className="text-[15px] text-muted">{p.weekday}</p>
                      <p className={cx("text-[22px] font-semibold leading-tight text-ink nums", cancelled && "line-through decoration-1")}>
                        {p.date} · {p.time}
                      </p>
                    </div>
                    <span className={cx("rounded-full px-2.5 py-1 text-[14px] font-medium", cancelled || past ? "bg-surface text-ink-2 ring-1 ring-line" : "bg-success-soft text-success")}>
                      {cancelled ? t("Cancelled", "已取消") : past ? t("Past", "已过") : t("Confirmed", "已确认")}
                    </span>
                  </div>
                  <div className="mt-2 flex flex-col gap-1 text-[16px] text-ink-2">
                    <p className="flex items-center gap-2">
                      <CalendarClock aria-hidden className="size-4 text-muted" />
                      {appointmentKind(a.kind, zh)}
                    </p>
                    <p className="flex items-center gap-2">
                      <Stethoscope aria-hidden className="size-4 text-muted" />
                      {a.clinician}
                    </p>
                    <p className="flex items-center gap-2">
                      <MapPin aria-hidden className="size-4 text-muted" />
                      {a.location}
                    </p>
                  </div>
                  {a.change_requested && !cancelled && (
                    <p className="mt-3 rounded-xl bg-warn-soft px-3 py-2 text-[16px] text-ink" data-testid="change-requested">
                      {a.requested_starts_at
                        ? t(
                            `You asked to move this to ${dateParts(a.requested_starts_at, a.timezone || DEFAULT_TZ, zh).short}. This time stays until the clinic confirms.`,
                            `您申请改到 ${dateParts(a.requested_starts_at, a.timezone || DEFAULT_TZ, zh).short}。诊所确认前，原时间不变。`,
                          )
                        : t("A change is in progress. This time stays until the clinic confirms.", "更改正在处理中。诊所确认前，原时间不变。")}
                    </p>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <section aria-labelledby="plan-reminders">
        <h3 id="plan-reminders" className="mb-2 text-[16px] font-semibold text-ink-2">
          {t("Reminders", "提醒")}
        </h3>
        {!reminders.length ? (
          <p className="text-[17px] text-muted">{t("No reminders.", "没有提醒。")}</p>
        ) : (
          <ul className="flex flex-col gap-3" data-testid="reminders">
            {reminders.map((r) => {
              const active = r.status === "approved";
              return (
                <li key={r.id} className={cx("rounded-2xl border border-line p-4", !active && "bg-sunken")}>
                  <div className="flex items-start gap-3">
                    <span aria-hidden className="mt-0.5 text-ink-2">
                      {active ? <BellRing className="size-5" /> : <BellOff className="size-5" />}
                    </span>
                    <div className="min-w-0 flex-1">
                      <p lang={r.patient_language} className="text-[17px] leading-snug text-ink">
                        {r.patient_text}
                      </p>
                      <p className="mt-1 text-[15px] text-ink-2 nums">
                        {active
                          ? r.next_due_at
                            ? t(`Next: ${dateParts(r.next_due_at, r.timezone, zh).short}`, `下一次：${dateParts(r.next_due_at, r.timezone, zh).short}`)
                            : t(`Daily at ${r.local_times.join(", ")}`, `每天 ${r.local_times.join("、")}`)
                          : reminderStatus(r.status, zh)}
                      </p>
                    </div>
                  </div>
                  {active && (
                    <Button
                      className="mt-3"
                      size="lg"
                      variant="secondary"
                      loading={busy === r.id}
                      onClick={async () => {
                        setBusy(r.id);
                        setErr(null);
                        try {
                          await onStop(r.id);
                        } catch {
                          setErr(t("Couldn't stop it. Please try again.", "没有成功，请再试一次。"));
                        } finally {
                          setBusy(null);
                        }
                      }}
                      icon={<BellOff aria-hidden />}
                      data-testid="stop-reminder"
                    >
                      {t("Stop these reminders", "停止这些提醒")}
                    </Button>
                  )}
                </li>
              );
            })}
          </ul>
        )}
        {err && (
          <div className="mt-3">
            <Notice tone="danger">{err}</Notice>
          </div>
        )}
      </section>
    </div>
  );
}

function reminderStatus(s: string, zh: boolean) {
  const m: Record<string, [string, string]> = {
    stopped: ["Stopped", "已停止"],
    cancelled: ["Cancelled", "已取消"],
    completed: ["Finished", "已结束"],
    invalidated: ["Paused", "已暂停"],
  };
  return (m[s] ?? [s, s])[zh ? 1 : 0];
}
