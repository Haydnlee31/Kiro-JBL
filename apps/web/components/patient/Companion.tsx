"use client";
// Kiro Companion (patient side). A separate, opt-in AI channel. Kiro is always shown as Kiro (the brand avatar), never
// as a person or as staff. From every companion screen the patient reaches the human nurse in one tap.
import { Bell, Check, Flame, Keyboard, Mic, MicOff, Phone, PhoneCall, PhoneOff, RotateCw, SendHorizontal, Settings2, ShieldAlert, Trash2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { CheckIn, CompanionHome, CompanionMemory, CompanionSession, CompanionTurn, Nudge } from "@kiro/contracts";
import { api, ApiError } from "@/lib/api";
import { FamilyRelease } from "../family/FamilyRelease";
import { FamilySessionControls } from "../family/FamilySessionControls";
import type { FamilyAgent, FamilyLink } from "@/lib/family";
import { companionCallStatus, useCompanionVoice } from "@/lib/companion";
import { CallOrb } from "./CallOrb";
import styles from "./CompanionCall.module.css";
import { KiroWordmark } from "../brand/Logo";
import { KiroAvatar, KiroOrb, toAvatarState } from "../brand/KiroAvatar";
import { FamilyAvatar } from "../family/FamilyAvatar";
import { useStickyScroll } from "../Captions";
import { Button, Dialog, Notice, Switch, cx, inputCls } from "../ui";

type T = (en: string, zh: string) => string;

// Kept for older imports; new code uses <KiroAvatar/> directly.
export { KiroOrb };

// ------------------------------------------------------------------ home entry & nudge

export function CompanionEntry({ home, language, zh, onOpen, onCheckin }: { home: CompanionHome; language: string; zh: boolean; onOpen: () => void; onCheckin: () => void }) {
  const t: T = (en, cn) => (zh ? cn : en);
  const enabled = home.profile.enabled;
  const today = home.today;
  const confirmed = today?.status === "confirmed";
  const pending = today && today.status === "in_progress" && hasAny(today);
  const status = !enabled ? t("Say hello", "认识一下") : confirmed ? t("Today's check-in is done", "今天的问候已完成") : t("How are you today?", "今天过得怎么样？");
  const dialectHint: string | null = null;
  void language;
  return (
    <div className="flex min-w-0 flex-col" data-testid="companion-entry">
      <button
        type="button"
        onClick={onOpen}
        data-testid="open-companion"
        className="flex min-h-[72px] items-center gap-3 rounded-2xl border border-line bg-dawn-soft px-3 py-2.5 text-left shadow-card transition-colors hover:border-line-strong"
      >
        <KiroAvatar size={40} />
        <span className="min-w-0 flex-1">
          <span className="block text-[17px] font-semibold leading-tight text-ink">
            Kiro <span className="whitespace-nowrap text-[13px] font-medium text-muted">{t("AI companion", "AI 陪伴")}</span>
          </span>
          <span className="mt-0.5 block text-[14px] leading-snug text-ink-2">
            {dialectHint ?? status}
            {enabled && home.streak_days >= 2 && (
              <span className="ml-1.5 inline-flex items-center gap-0.5 whitespace-nowrap" data-testid="streak">
                <Flame aria-hidden className="size-3.5 text-warn" />
                {t(`${home.streak_days} days`, `${home.streak_days} 天`)}
              </span>
            )}
          </span>
        </span>
      </button>
      {pending && (
        <button type="button" onClick={onCheckin} className="mt-1 inline-flex min-h-11 items-center self-start px-1 text-[15px] font-medium text-accent-ink underline underline-offset-4" data-testid="confirm-checkin-link">
          {t("Check today's notes", "确认今天的记录")}
        </button>
      )}
    </div>
  );
}

export function NudgeBanner({ nudge, zh, onOpen, onDismiss }: { nudge: Nudge; zh: boolean; onOpen: () => void; onDismiss: () => void }) {
  return (
    <section className="anim-in rounded-2xl border border-line bg-surface p-4 shadow-card" role="status" data-testid="nudge-banner" aria-label={nudge.title}>
      <div className="flex items-start gap-3">
        <KiroAvatar size={36} />
        <div className="min-w-0 flex-1">
          <p className="text-[18px] font-semibold leading-snug text-ink" lang={nudge.language}>
            {nudge.title}
          </p>
          <p className="mt-0.5 text-[16px] leading-snug text-ink-2" lang={nudge.language}>
            {nudge.body}
          </p>
        </div>
      </div>
      <div className="mt-3 flex gap-2 pl-12">
        <Button size="lg" variant="primary" onClick={onOpen} data-testid="nudge-open">
          {zh ? "现在聊聊" : "Chat now"}
        </Button>
        <Button size="lg" variant="ghost" onClick={onDismiss} data-testid="nudge-dismiss">
          {zh ? "稍后" : "Later"}
        </Button>
      </div>
    </section>
  );
}

// ------------------------------------------------------------------ onboarding (opt-in, explicit)

export function CompanionOnboarding({ open, zh, home, onClose, onEnabled }: { open: boolean; zh: boolean; home: CompanionHome; onClose: () => void; onEnabled: () => void }) {
  const t: T = (en, cn) => (zh ? cn : en);
  const [nudges, setNudges] = useState(true);
  const [time, setTime] = useState(home.profile.checkin_time);
  const [memory, setMemory] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const points = [
    t("I'm Kiro, an AI companion, not a nurse or a person. My voice is computer-made.", "我是 Kiro，一个人工智能陪伴助手，不是护士，也不是真人。我的声音是电脑合成的。"),
    t("Your care team sees our check-ins, and anything that sounds worrying, so they can help.", "您的护理团队能看到我们的每日问候，以及需要关心的情况，这样他们能及时帮您。"),
    t(`I can't give medical advice. For health questions, call your nurse. In an emergency, call ${home.emergency_number}.`, `我不能提供医疗建议。健康问题请找护士。紧急情况请拨打 ${home.emergency_number}。`),
  ];
  async function enable() {
    setBusy(true);
    setErr(null);
    try {
      await api.updateCompanionProfile({ enabled: true, acknowledge_ai: true, nudges_enabled: nudges, checkin_time: time, memory_enabled: memory });
      onEnabled();
    } catch {
      setErr(t("Couldn't turn on Kiro. Please try again.", "没有开启成功，请再试一次。"));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog open={open} onClose={onClose} title={t("Meet Kiro", "认识 Kiro")}>
      <div className="flex flex-col gap-5" data-testid="companion-onboarding">
        <div className="flex items-center gap-4">
          <KiroAvatar size={72} />
          <p className="text-[18px] leading-snug text-ink">{t("Hello! I'd love to chat with you each day and ask how you're doing.", "您好！我想每天陪您聊聊天，问问您过得怎么样。")}</p>
        </div>
        <ul className="flex flex-col gap-3">
          {points.map((p) => (
            <li key={p} className="flex gap-3 text-[17px] leading-snug text-ink">
              <Check aria-hidden className="mt-1 size-5 shrink-0 text-accent" />
              <span>{p}</span>
            </li>
          ))}
        </ul>
        <div className="flex flex-col gap-4 rounded-xl bg-sunken p-4">
          <Switch
            size="lg"
            labelPosition="start"
            checked={nudges}
            onChange={setNudges}
            testId="onboard-nudges"
            label={t("A gentle daily reminder in this app", "每天在应用里轻轻提醒我")}
            description={<span className="text-[15px]">{t("Kiro never phones you. You decide when to chat.", "Kiro 不会打电话给您，由您决定什么时候聊。")}</span>}
          />
          {nudges && (
            <label className="flex items-center justify-between gap-3 whitespace-nowrap text-[16px] text-ink-2">
              {t("Remind me at", "提醒时间")}
              <input type="time" value={time} onChange={(e) => setTime(e.target.value)} className={cx(inputCls, "h-12! w-36 text-[17px]!")} />
            </label>
          )}
          <Switch
            size="lg"
            labelPosition="start"
            checked={memory}
            onChange={setMemory}
            testId="onboard-memory"
            label={t("Remember things I share", "记住我分享的小事")}
            description={<span className="text-[15px]">{t("Like family or hobbies. You can see and delete them any time.", "比如家人或爱好。您可以随时查看和删除。")}</span>}
          />
        </div>
        <p className="text-[15px] leading-snug text-muted">
          {t("What you say goes to an AI service so Kiro can reply. Chats are kept for 30 days.", "您说的话会发送给人工智能服务，让 Kiro 能回应。聊天记录保存30天。")}
        </p>
        {err && <Notice tone="danger">{err}</Notice>}
        <div className="flex flex-col gap-2">
          <Button size="xl" variant="primary" loading={busy} onClick={() => void enable()} data-testid="enable-companion">
            {t("Turn on Kiro", "开启 Kiro")}
          </Button>
          <Button size="lg" variant="ghost" onClick={onClose}>
            {t("Not now", "暂时不要")}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

// ------------------------------------------------------------------ check-in confirmation

const CHOICES: { key: keyof Pick<CheckIn, "mood" | "sleep" | "appetite" | "pain" | "medication">; en: string; zh: string; opts: { v: string | number; en: string; zh: string }[] }[] = [
  { key: "mood", en: "Mood", zh: "心情", opts: [{ v: 1, en: "Very low", zh: "很差" }, { v: 2, en: "Low", zh: "不太好" }, { v: 3, en: "Okay", zh: "一般" }, { v: 4, en: "Good", zh: "好" }, { v: 5, en: "Very good", zh: "很好" }] },
  { key: "sleep", en: "Sleep", zh: "睡眠", opts: [{ v: "good", en: "Good", zh: "好" }, { v: "ok", en: "Okay", zh: "一般" }, { v: "poor", en: "Poor", zh: "不好" }] },
  { key: "appetite", en: "Meals", zh: "饮食", opts: [{ v: "normal", en: "Normal", zh: "正常" }, { v: "reduced", en: "Less", zh: "吃得少" }, { v: "poor", en: "Very little", zh: "几乎没吃" }] },
  { key: "pain", en: "Pain", zh: "疼痛", opts: [{ v: "none", en: "None", zh: "不痛" }, { v: "mild", en: "A little", zh: "有点痛" }, { v: "severe", en: "A lot", zh: "很痛" }] },
  { key: "medication", en: "Medicine", zh: "吃药", opts: [{ v: "taken", en: "Taken", zh: "已吃" }, { v: "not_taken", en: "Not taken", zh: "没吃" }, { v: "unsure", en: "Not sure", zh: "不确定" }] },
];

function hasAny(c: CheckIn) {
  return c.mood != null || !!c.sleep || !!c.appetite || !!c.pain || !!c.medication;
}

export function CheckinConfirm({ checkin, zh, onDone }: { checkin: CheckIn; zh: boolean; onDone: (c: CheckIn) => void }) {
  const t: T = (en, cn) => (zh ? cn : en);
  const [vals, setVals] = useState<Record<string, string | number | null>>({
    mood: checkin.mood, sleep: checkin.sleep, appetite: checkin.appetite, pain: checkin.pain, medication: checkin.medication,
  });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  async function confirm() {
    setBusy(true);
    setErr(null);
    try {
      const c = await api.confirmCheckin(checkin.id, { expected_version: checkin.version, ...(vals as Record<string, never>) });
      onDone(c);
    } catch (e) {
      setErr(e instanceof ApiError && e.status === 409 ? t("Kiro just updated this. Please check again.", "Kiro 刚刚更新了记录，请再看一次。") : t("Couldn't save. Please try again.", "没有保存成功，请再试一次。"));
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="flex flex-col gap-4" data-testid="checkin-confirm" aria-label={t("Today's check-in", "今天的记录")}>
      <p className="text-[17px] leading-snug text-ink-2">{t("Here's what I noted today. Change anything that isn't right.", "这是我今天记下的内容。不对的地方您可以改。")}</p>
      {CHOICES.map((row) => (
        <fieldset key={row.key}>
          <legend className="mb-1.5 text-[16px] font-semibold text-ink">{zh ? row.zh : row.en}</legend>
          <div className="flex flex-wrap gap-2">
            {row.opts.map((o) => {
              const on = vals[row.key] === o.v;
              return (
                <button
                  key={String(o.v)}
                  type="button"
                  aria-pressed={on}
                  onClick={() => setVals((v) => ({ ...v, [row.key]: on ? null : o.v }))}
                  className={cx(
                    "min-h-12 rounded-full border px-4 text-[17px] font-medium transition-colors",
                    on ? "border-ink bg-ink text-bg" : "border-line-strong bg-surface text-ink hover:bg-sunken",
                  )}
                  data-testid={`checkin-${row.key}-${o.v}`}
                >
                  {zh ? o.zh : o.en}
                </button>
              );
            })}
          </div>
        </fieldset>
      ))}
      {err && <Notice tone="danger">{err}</Notice>}
      <Button size="xl" variant="primary" loading={busy} onClick={() => void confirm()} data-testid="checkin-confirm-button" icon={<Check aria-hidden />}>
        {t("Looks right", "没问题")}
      </Button>
      <p className="text-center text-[15px] text-muted">{t("Shared with your care team.", "会分享给您的护理团队。")}</p>
    </section>
  );
}

// ------------------------------------------------------------------ companion screen

function RoundButton({
  label,
  icon,
  onClick,
  tone = "plain",
  pressed,
  disabled,
  testId,
}: {
  label: string;
  icon: React.ReactNode;
  onClick: () => void;
  tone?: "plain" | "on" | "end";
  pressed?: boolean;
  disabled?: boolean;
  testId: string;
}) {
  return (
    <div className="flex w-20 flex-col items-center gap-1.5">
      <button
        type="button"
        onClick={onClick}
        aria-pressed={pressed}
        aria-label={label}
        disabled={disabled}
        data-testid={testId}
        className={cx(
          "inline-flex size-16 items-center justify-center rounded-full transition-[background-color,transform] duration-150 active:scale-95 disabled:opacity-40 [&_svg]:size-6",
          tone === "plain" && "border border-line-strong bg-surface text-ink shadow-card hover:bg-sunken",
          tone === "on" && "bg-ink text-bg",
          tone === "end" && "bg-danger text-white hover:bg-danger-hover",
        )}
      >
        {icon}
      </button>
      <span aria-hidden className="text-[15px] font-medium text-ink-2">
        {label}
      </span>
    </div>
  );
}

export function CompanionScreen({
  session,
  turns,
  home,
  checkin,
  zh,
  nurseName,
  onCallNurse,
  onClosed,
  onLocalTurns,
  familyAgent,
  familyLink,
  refreshFamily,
}: {
  session: CompanionSession;
  turns: CompanionTurn[];
  home: CompanionHome;
  checkin: CheckIn | null;
  zh: boolean;
  nurseName: string;
  onCallNurse: () => void;
  onClosed: () => void;
  onLocalTurns: (ts: CompanionTurn[], s: CompanionSession) => void;
  familyAgent?: FamilyAgent;
  familyLink?: FamilyLink;
  refreshFamily?: () => Promise<void>;
}) {
  const t: T = (en, cn) => (zh ? cn : en);
  const ended = session.status === "ended";
  const familyVoiceAllowed = !familyAgent || (familyAgent.enabled && familyAgent.patient_voice_consent && familyAgent.voice_kind === "personal" && familyAgent.voice_status === "ready");
  const voiceWanted = session.mode === "voice" && !ended && familyVoiceAllowed;
  const [typing, setTyping] = useState(session.mode === "text");
  const reflectedLight = useRef<HTMLDivElement>(null);
  const standardKiro = !session.family_agent_id && !familyAgent;
  const voice = useCompanionVoice(session.id, voiceWanted && !typing, standardKiro);
  const [checkinFinished, setCheckinFinished] = useState(false);
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [stage, setStage] = useState<"chat" | "wrapup">(ended ? "wrapup" : "chat");
  const listRef = useStickyScroll<HTMLDivElement>(turns.length);
  const lastKiro = [...turns].reverse().find((x) => x.role === "kiro");
  const urgent = turns.some((x) => x.kind === "safety");
  const activity = sending ? "thinking" : session.activity;
  const avatarState = toAvatarState(activity);
  const voiceWithdrawn = ended && ["family_voice_revoked", "voice_paused", "voice_deleted"].includes(session.end_reason ?? "");
  const companionName = familyAgent?.name ?? "Kiro";
  const usingVoice = voiceWanted && !typing;
  const inKiroCall = standardKiro && usingVoice && stage === "chat";
  const callStatus = companionCallStatus(voice, session.voice_status, activity);
  const canListen = callStatus === "listening";
  const callState = callStatus === "speaking" || callStatus === "thinking" || canListen ? callStatus : "idle";
  const displayState = usingVoice ? callState : avatarState === "thinking" ? "thinking" : "idle";
  const offerTyping = usingVoice && (callStatus === "failed" || callStatus === "agent-delayed" || callStatus === "voice-trouble" || !!voice.micError);
  const compactOrb = urgent || offerTyping || callStatus === "sound-blocked";
  const callLabel = {
    connecting: t("Connecting…", "正在连接…"),
    reconnecting: t("Reconnecting…", "正在重新连接…"),
    failed: t("Voice unavailable", "语音暂不可用"),
    "voice-trouble": t("Voice is having trouble", "语音暂时出现问题"),
    "waiting-for-agent": t(`Waiting for ${companionName} to join…`, `正在等 ${companionName} 加入…`),
    "agent-delayed": t(`${companionName} hasn’t joined yet`, `${companionName} 尚未加入`),
    "waiting-for-mic": t("Waiting for microphone access…", "正在等待麦克风权限…"),
    "sound-blocked": t("Sound is paused", "声音已暂停"),
    "mic-off": t("Microphone off", "麦克风已关闭"),
    listening: t("Listening", "在听"),
    speaking: t(`${companionName} is speaking`, `${companionName} 正在说话`),
    thinking: t("Thinking…", "想一想…"),
  }[callStatus];

  async function send() {
    const body = text.trim();
    if (!body || sending) return;
    setSending(true);
    setErr(null);
    try {
      const r = await api.sayToCompanion(session.id, body);
      onLocalTurns([r.patient_turn, r.kiro_turn], r.session);
      setText("");
    } catch {
      setErr(t("Not sent. Please try again.", "没有发送成功，请再试一次。"));
    } finally {
      setSending(false);
    }
  }
  async function end() {
    voice.leave();
    try {
      const s = await api.endCompanion(session.id);
      onLocalTurns([], s);
    } catch {
      /* already ended */
    }
    setStage("wrapup");
  }
  const activityLabel = usingVoice ? callLabel : displayState === "thinking" ? t("Thinking…", "想一想…") : "";

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={familyAgent ? t("Family AI companion","家属 AI 陪伴助手") : t("Talking with Kiro, your AI companion", "和 Kiro（AI 陪伴）聊天")}
      className={cx("fixed inset-0 z-40 flex flex-col bg-dawn-soft", inKiroCall && `theme-dark ${styles.call}`)}
      data-testid="companion-screen"
      data-session-status={session.status}
      lang={zh ? "zh" : "en"}
    >
      {inKiroCall && <div ref={reflectedLight} className={styles.reflection} aria-hidden="true" />}
      <div className={cx("safe-top mx-auto flex w-full max-w-xl min-h-0 flex-1 flex-col px-4", inKiroCall && styles.layout,
        inKiroCall && !compactOrb && !err && lastKiro?.kind !== "closing" && styles.landscape)}>
        <header className={cx("flex items-center gap-3 py-3", inKiroCall && styles.header)}>
          <div className="min-w-0 flex-1">
            <p className="text-[20px] font-semibold leading-tight text-ink">{inKiroCall ? <KiroWordmark height={26} theme="dark" /> : companionName}</p>
            <p className="text-[14px] font-medium text-muted" data-testid="ai-label">
              {familyAgent ? t(`AI companion · ${familyAgent.caregiver_name}`,`AI 陪伴助手 · ${familyAgent.caregiver_name}`) : t("AI companion", "AI 陪伴")}
            </p>
          </div>
          <Button size="lg" variant="secondary" onClick={onCallNurse} icon={<Phone aria-hidden />} data-testid="companion-call-nurse">
            {t("Call nurse", "呼叫护士")}
          </Button>
        </header>

        {familyAgent && familyLink && refreshFamily && !ended && (
          <FamilySessionControls
            agent={familyAgent}
            link={familyLink}
            stopAudio={voice.leave}
            refresh={refreshFamily}
            t={t}
          />
        )}
        {stage === "wrapup" || (ended && familyAgent) ? (
          <div className="min-h-0 flex-1 overflow-y-auto pb-6">
            {voiceWithdrawn && (
              <Notice tone="warn">
                {t("Voice permission changed. This session ended. You can return home and start a new text chat.", "语音许可发生变化，本次对话已结束。您可以返回主页开始新的文字对话。")}
              </Notice>
            )}
            {checkin && !checkinFinished && checkin.status === "in_progress" && hasAny(checkin) ? (
              <div className="rounded-2xl border border-line bg-surface p-5 shadow-card">
                <div className="mb-3 flex items-center gap-3">
                  {familyAgent ? <FamilyAvatar size={40} /> : <KiroAvatar size={40} />}
                  <h2 className="text-[20px] font-semibold text-ink">{t("Today's check-in", "今天的问候")}</h2>
                </div>
                <CheckinConfirm checkin={checkin} zh={zh} onDone={() => familyAgent ? setCheckinFinished(true) : onClosed()} />
                {familyAgent && (
                  <Button size="lg" variant="ghost" onClick={() => setCheckinFinished(true)}>
                    {t("Skip this check-in", "跳过此记录")}
                  </Button>
                )}
              </div>
            ) : familyAgent && familyLink ? (
              <FamilyRelease key={session.id + "-" + familyLink.version} caregiver={familyAgent.caregiver_name} sessionId={session.id} t={t} onDone={onClosed} />
            ) : (
              <div className="flex flex-col items-center gap-5 pt-16 text-center">
                {familyAgent ? <FamilyAvatar size={120} /> : <KiroAvatar size={120} data-testid="kiro-orb" label="Kiro" />}
                <p className="max-w-xs text-[20px] leading-snug text-ink">{t("Thank you for chatting with me. Talk again whenever you like.", "谢谢您陪我聊天。想聊的时候随时找我。")}</p>
                <Button size="xl" variant="primary" onClick={onClosed} className="mt-4 w-full max-w-sm" data-testid="companion-done">
                  {t("Done", "好的")}
                </Button>
              </div>
            )}
          </div>
        ) : (
          <>
            <div className={inKiroCall ? styles.stage : cx("flex flex-col items-center gap-3 transition-calm", turns.length > 2 || urgent ? "pt-1 pb-3" : "pt-8 pb-6")}>
              {inKiroCall ? (
                <CallOrb
                  state={callState}
                  reflectedLight={reflectedLight}
                  compact={compactOrb}
                  label={callLabel}
                  readSignal={() => ({
                    ...voice.spectrum.current,
                    level: voice.levels.current.kiro,
                    microphone: canListen ? voice.levels.current.me * 0.5 : 0,
                  })}
                />
              ) : familyAgent ? (
                <FamilyAvatar state={displayState} size={urgent ? 88 : turns.length > 2 ? 120 : 176} />
              ) : <KiroAvatar
                state={displayState}
                size={urgent ? 88 : turns.length > 2 ? 120 : 176}
                level={() => {
                  const l = voice.levels.current;
                  if (!l) return 0;
                  return displayState === "speaking" ? l.kiro : displayState === "listening" ? l.me * 0.7 : 0;
                }}
                label={activityLabel || companionName}
                data-testid="kiro-orb"
              />}
              <p className={inKiroCall ? styles.activity : "min-h-7 text-[18px] text-ink-2"} role="status" data-testid="companion-activity" data-activity={usingVoice ? callStatus : displayState}>
                {activityLabel}
              </p>
              {usingVoice && voice.micError && (
                <Notice tone="warn">{t("Your microphone is off, so I can't hear you. You can type instead.", "麦克风没有打开，我听不到您。您可以打字。")}</Notice>
              )}
              {usingVoice && callStatus === "sound-blocked" && <Button size="lg" variant="secondary" onClick={voice.unlock}>{t("Enable sound", "开启声音")}</Button>}
              {familyAgent && session.voice_status === "unavailable" && (
                <Notice tone="warn">{t("The family voice is unavailable. You can continue here by text.", "家属声音暂时不可用，您可以继续在这里用文字聊天。")}</Notice>
              )}
            </div>

            {inKiroCall && turns.length > 0 && <div className={styles.transcriptLabel}>{t("Conversation", "对话")}</div>}
            <div ref={listRef} className={cx("scroll-quiet min-h-0 flex-1 overflow-y-auto rounded-sm", inKiroCall && styles.transcript)} data-testid="companion-turns" tabIndex={0} role="log" aria-label={t(`Conversation with ${companionName}`, `和 ${companionName} 的对话`)}>
              <ol className="flex flex-col gap-3 pb-3">
                {turns.map((x) => (
                  <li key={x.id} className={cx("flex", x.role === "patient" ? "justify-end" : "justify-start")} data-testid="companion-turn" data-role={x.role} data-kind={x.kind}>
                    {x.kind === "safety" ? (
                      <SafetyCard turn={x} home={home} zh={zh} nurseName={nurseName} onCallNurse={onCallNurse} />
                    ) : (
                      <div
                        className={cx(
                          "max-w-[85%] rounded-[22px] px-4 py-2.5 text-[18px] leading-relaxed",
                          x.role === "patient" ? "rounded-br-md bg-ink text-bg" : "rounded-bl-md border border-line bg-surface text-ink shadow-card",
                        )}
                      >
                        <p lang={x.language}>{x.text}</p>
                        {x.role === "kiro" && x.suggest_nurse && (
                          <button type="button" onClick={onCallNurse} className="mt-1 inline-flex min-h-11 items-center gap-1.5 text-[16px] font-semibold text-accent-ink underline underline-offset-4">
                            <PhoneCall aria-hidden className="size-4" /> {t(`Call ${nurseName}`, `呼叫${nurseName}`)}
                          </button>
                        )}
                      </div>
                    )}
                  </li>
                ))}
              </ol>
            </div>

            {lastKiro?.kind === "closing" && <p className="pb-1 text-center text-[16px] text-ink-2">{t("Tap End when you're ready.", "准备好了就按“结束”。")}</p>}

            {(!usingVoice || offerTyping) && (
              <form
                className="flex items-end gap-2 pb-2"
                onSubmit={(e) => {
                  e.preventDefault();
                  void send();
                }}
              >
                <label htmlFor="kiro-input" className="sr-only">
                  {t(`Message to ${companionName}`, `给 ${companionName} 的话`)}
                </label>
                <textarea
                  id="kiro-input"
                  rows={1}
                  value={text}
                  onChange={(e) => {
                    setText(e.target.value);
                    if (offerTyping) setTyping(true);
                  }}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                      e.preventDefault();
                      void send();
                    }
                  }}
                  placeholder={familyAgent ? t("Write a message…", "写条消息…") : t(`Type to ${companionName}…`, `和 ${companionName} 说…`)}
                  data-testid="companion-input"
                  className="max-h-32 min-h-[52px] flex-1 resize-none rounded-[26px] border border-line-strong bg-surface px-4 py-3 text-[18px] placeholder:text-muted focus:border-accent focus:outline-none"
                />
                <Button size="lg" variant="primary" type="submit" className="h-[52px]" loading={sending} disabled={!text.trim()} data-testid="companion-send">
                  {t("Send", "发送")}
                </Button>
              </form>
            )}
            {err && (
              <p className="pb-2 text-[15px] text-danger" role="alert">
                {err}
              </p>
            )}

            <div className={cx("safe-bottom flex justify-center gap-8 pt-2 pb-5", inKiroCall && styles.controls)}>
              {usingVoice && (callStatus === "failed" || voice.micError ? (
                <RoundButton label={t("Retry voice", "重试语音")} onClick={voice.retry} icon={<RotateCw aria-hidden />} testId="companion-retry" />
              ) : (
                <RoundButton
                  label={voice.muted ? t("Unmute", "开麦") : t("Mute", "静音")}
                  tone={voice.muted ? "on" : "plain"}
                  pressed={voice.muted}
                  onClick={() => {
                    voice.unlock();
                    voice.toggleMute();
                  }}
                  disabled={voice.state !== "connected" || !voice.micReady}
                  icon={voice.muted ? <MicOff aria-hidden /> : <Mic aria-hidden />}
                  testId="companion-mute"
                />
              ))}
              {usingVoice && voice.state === "connected" && voice.micReady && !voice.muted && (
                <RoundButton
                  label={t("Done speaking", "说完了")}
                  tone="on"
                  onClick={() => {
                    voice.unlock();
                    voice.commitTurn();
                  }}
                  icon={<SendHorizontal aria-hidden />}
                  testId="companion-done-speaking"
                />
              )}
              <RoundButton label={t("End", "结束")} tone="end" onClick={() => void end()} icon={<PhoneOff aria-hidden />} testId="companion-end" />
              {voiceWanted && <RoundButton label={typing ? t("Use voice","使用语音") : t("Type", "打字")} tone={typing ? "on" : "plain"} pressed={typing} onClick={() => setTyping((v) => !v)} icon={typing?<Mic aria-hidden/>:<Keyboard aria-hidden />} testId="companion-type-toggle" />}
            </div>
          </>
        )}
      </div>
    </div>
  );
}

function SafetyCard({ turn, home, zh, nurseName, onCallNurse }: { turn: CompanionTurn; home: CompanionHome; zh: boolean; nurseName: string; onCallNurse: () => void }) {
  const t: T = (en, cn) => (zh ? cn : en);
  const crisis = /SOS|1767|辅导员/.test(turn.text);
  return (
    <div className="w-full rounded-2xl border-2 border-danger/50 bg-surface p-4 shadow-raised" role="alert" data-testid="safety-card">
      <p className="mb-2 inline-flex items-center gap-2 text-[17px] font-semibold text-danger">
        <ShieldAlert aria-hidden className="size-5" /> {t("Your nurse has been alerted", "已通知您的护士")}
      </p>
      <p lang={turn.language} className="text-[19px] leading-snug text-ink">
        {turn.text}
      </p>
      <div className="mt-4 grid gap-2.5">
        <a
          href={`tel:${home.emergency_number}`}
          className="inline-flex min-h-14 items-center justify-center gap-2 rounded-full bg-danger px-5 text-[19px] font-semibold text-white hover:bg-danger-hover"
          data-testid="call-emergency"
        >
          <Phone aria-hidden className="size-5" /> {t(`Call ${home.emergency_number} (emergency)`, `拨打 ${home.emergency_number}（紧急）`)}
        </a>
        {crisis && (
          <a href={`tel:${home.crisis_line}`} className="inline-flex min-h-12 items-center justify-center gap-2 rounded-full border border-line-strong bg-surface px-5 text-[17px] font-semibold text-ink hover:bg-sunken">
            <Phone aria-hidden className="size-5" /> {t(`Call ${home.crisis_line_name} ${home.crisis_line}`, `拨打 ${home.crisis_line}（${home.crisis_line_name}）`)}
          </a>
        )}
        <Button size="xl" variant="secondary" onClick={onCallNurse} icon={<PhoneCall aria-hidden />}>
          {t(`Call ${nurseName}`, `呼叫${nurseName}`)}
        </Button>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ settings (memories, reminder time, turn off)

export function CompanionSettings({ open, zh, home, onClose, onChanged }: { open: boolean; zh: boolean; home: CompanionHome; onClose: () => void; onChanged: () => void }) {
  const t: T = (en, cn) => (zh ? cn : en);
  const [mems, setMems] = useState<CompanionMemory[] | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (open && home.profile.memory_enabled) void api.memories().then(setMems).catch(() => setMems([]));
  }, [open, home.profile.memory_enabled]);
  async function patch(body: Parameters<typeof api.updateCompanionProfile>[0]) {
    setBusy(true);
    try {
      await api.updateCompanionProfile(body);
      onChanged();
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog open={open} onClose={onClose} title={t("Kiro settings", "Kiro 设置")}>
      <div className="flex flex-col gap-5" data-testid="companion-settings">
        <Switch
          size="lg"
          labelPosition="start"
          checked={home.profile.nudges_enabled}
          disabled={busy}
          onChange={(v) => void patch({ nudges_enabled: v })}
          label={t("Daily reminder in this app", "每天在应用里提醒我")}
          description={<span className="text-[15px]">{t(`Around ${home.profile.checkin_time}. Kiro never phones you.`, `大约 ${home.profile.checkin_time}。Kiro 不会打电话给您。`)}</span>}
        />
        <Switch
          size="lg"
          labelPosition="start"
          checked={home.profile.memory_enabled}
          disabled={busy}
          testId="settings-memory"
          onChange={(v) => void patch({ memory_enabled: v })}
          label={t("Remember things I share", "记住我分享的小事")}
          description={<span className="text-[15px]">{t("Turning this off deletes everything Kiro remembered.", "关闭后，Kiro 记住的内容会全部删除。")}</span>}
        />
        {home.profile.memory_enabled && (
          <section>
            <h3 className="mb-2 text-[16px] font-semibold text-ink">{t("What Kiro remembers", "Kiro 记住的内容")}</h3>
            {mems === null ? null : mems.length === 0 ? (
              <p className="text-[16px] text-muted">{t("Nothing yet.", "还没有。")}</p>
            ) : (
              <ul className="flex flex-col gap-2" data-testid="memories">
                {mems.map((m) => (
                  <li key={m.id} className="flex items-center gap-2 rounded-xl border border-line py-1 pr-1 pl-4">
                    <span className="min-w-0 flex-1 text-[16px] text-ink">{m.text}</span>
                    <button
                      type="button"
                      aria-label={t(`Forget: ${m.text}`, `删除：${m.text}`)}
                      className="inline-flex size-12 items-center justify-center rounded-full text-ink-2 hover:bg-sunken"
                      onClick={() => void api.forgetMemory(m.id).then(() => setMems((xs) => xs?.filter((x) => x.id !== m.id) ?? []))}
                    >
                      <Trash2 aria-hidden className="size-5" />
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>
        )}
        <Button size="lg" variant="danger" disabled={busy} onClick={() => void patch({ enabled: false, memory_enabled: false }).then(onClose)} data-testid="disable-companion">
          {t("Turn off Kiro", "关闭 Kiro")}
        </Button>
      </div>
    </Dialog>
  );
}

export const SettingsIcon = Settings2;
export const NudgeIcon = Bell;
