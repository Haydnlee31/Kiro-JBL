"use client";
// Patient call screen: calm, dark, full screen. The patient always talks to a human nurse; the nurse is the centre of
// the screen and glows with their voice. Kiro sits small between them: it shows captions after both people opt in and, if the patient turns on "Listen to Kiro", reads the nurse's translated words into the
// patient's own ear. Kiro offers that gently when the two speak different languages.
import { Captions as CaptionsIcon, Check, MessageSquareText, Mic, MicOff, Phone, PhoneCall, PhoneOff, SendHorizontal, Volume1, Volume2, VolumeX } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Call, TranscriptSegment } from "@kiro/contracts";
import { api } from "@/lib/api";
import type { CallMedia } from "@/lib/call";
import { unansweredCopy } from "@/lib/format";
import type { Cue } from "@/lib/store";
import { CUE_TEXT, FinalCaptionAnnouncer, GapMarker, useStickyScroll } from "../Captions";
import { useListenNudge, useVoiceGlow } from "../callAssist";
import { Button, SegmentedControl, Switch, cx } from "../ui";
import { Portrait, RoundAction, StateLine, type StateKey } from "../HumanCallControls";
import { CallOrb } from "./CallOrb";
import styles from "./HumanCall.module.css";

function useElapsed(fromIso: string | null | undefined) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!fromIso) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [fromIso]);
  if (!fromIso) return 0;
  return Math.max(0, Math.floor((now - new Date(fromIso).getTime()) / 1000));
}

const mmss = (s: number) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;

export interface CallScreenProps {
  call: Call;
  myId: string;
  zh: boolean;
  lang: string;
  clinicName: string;
  media: CallMedia;
  segments: TranscriptSegment[];
  incomingCue?: Cue | null;
  captionsAllowed: boolean;
  callbackState: "idle" | "sending" | "sent" | "error";
  onCancel: () => void;
  onEnd: () => void;
  onAccept: () => void;
  onDecline: () => void;
  onClose: () => void;
  onLeaveMessage: () => void;
  onRequestCallback: () => void;
  onConsent: (v: boolean) => Promise<void>;
  busy: boolean;
  /** Defaults to the API. The design page passes a stand-in for its scripted demo call. */
  sendCue?: (callId: string, kind: Cue["kind"]) => Promise<unknown>;
}

export function CallScreen(p: CallScreenProps) {
  const { call, myId, zh } = p;
  const t = (en: string, cn: string) => (zh ? cn : en);
  const iAmCaller = call.caller.id === myId;
  const other = iAmCaller ? call.callee : call.caller;
  const live = call.status === "accepted" || call.status === "active" || call.status === "reconnecting";
  const activeFor = useElapsed(live ? (call.active_at ?? call.accepted_at) : null);
  const unanswered = ["declined", "missed", "failed"].includes(call.status);
  const finished = call.status === "ended" || call.status === "cancelled";
  const glowRef = useRef<HTMLDivElement>(null);
  useVoiceGlow(glowRef, p.media.voiceLevels.other, p.media.voiceLevels.mine);

  let stateKey: StateKey | null = null;
  let stateLabel = "";
  if (call.status === "ringing") {
    stateKey = iAmCaller ? "ringing" : "incoming";
    stateLabel = iAmCaller ? t("Calling…", "正在呼叫…") : t("is calling you", "来电");
  } else if (live) {
    if (call.status === "reconnecting" || p.media.mediaState === "reconnecting" || p.media.mediaState === "disconnected") {
      stateKey = "reconnecting";
      stateLabel = t("Reconnecting…", "正在重新连接…");
    } else if (call.status === "active" && p.media.mediaState === "connected") {
      stateKey = "connected";
      stateLabel = mmss(activeFor);
    } else {
      stateKey = "connecting";
      stateLabel = t("Connecting…", "正在接通…");
    }
  }

  const captionsOn = !!call.patient_consent && !!call.staff_consent;
  const big = !live;

  return (
    <div
      ref={glowRef}
      role="dialog"
      aria-modal="true"
      aria-label={t(`Call with ${other.display_name}`, `与${other.display_name}通话`)}
      className={cx("fixed inset-0 z-40 flex flex-col bg-bg text-ink", styles.call)}
      data-testid="call-screen"
      data-call-state={call.status}
      lang={zh ? "zh" : "en"}
    >
      <div aria-hidden className={styles.aura} />
      <div className="safe-top mx-auto flex w-full max-w-xl min-h-0 flex-1 flex-col px-5">
        {/* who */}
        <div className={cx(styles.person, big ? (unanswered || finished ? "pt-12 pb-6" : "pt-[12vh] pb-8") : "pt-5 pb-2")}>
          <Portrait
            name={other.display_name}
            big={big}
            ringing={stateKey === "ringing" || stateKey === "incoming"}
            waiting={stateKey === "reconnecting" || stateKey === "connecting"}
          />
          <h2 className={styles.name}>{other.display_name}</h2>
          {big && other.role !== "patient" && <p className="mt-0.5 text-[16px] text-muted">{p.clinicName}</p>}
          {stateKey && (
            <div className={big ? "mt-3" : "mt-1"}>
              <StateLine stateKey={stateKey} label={stateLabel} big={big} />
            </div>
          )}
        </div>

        {/* body */}
        {unanswered ? (
          <Unanswered {...p} />
        ) : finished ? (
          <div className="flex flex-1 flex-col items-center gap-6 text-center">
            <p className="text-[20px] text-ink-2" role="status">
              {call.status === "ended" ? t("Call ended", "通话已结束") : t("Call cancelled", "已取消呼叫")}
            </p>
            <div className="mt-auto w-full max-w-sm pb-8 safe-bottom">
              <Button size="xl" variant="primary" onClick={p.onClose} className="w-full" data-testid="close-call">
                {t("Back to messages", "返回消息")}
              </Button>
            </div>
          </div>
        ) : live ? (
          <LiveBody key={call.id} {...p} captionsOn={captionsOn} />
        ) : (
          <>
            <div className="flex-1" />
            <div className="safe-bottom flex justify-center gap-10 pt-3 pb-6">
              {call.status === "ringing" && iAmCaller && (
                <RoundAction label={t("Cancel", "取消")} tone="end" onClick={p.onCancel} loading={p.busy} testId="cancel-call" icon={<PhoneOff />} />
              )}
              {call.status === "ringing" && !iAmCaller && (
                <>
                  <RoundAction label={t("Decline", "拒绝")} tone="end" onClick={p.onDecline} disabled={p.busy} testId="decline-call" icon={<PhoneOff />} />
                  <RoundAction label={t("Answer", "接听")} tone="answer" onClick={p.onAccept} loading={p.busy} testId="accept-call" icon={<Phone />} />
                </>
              )}
            </div>
          </>
        )}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------------------------------------ live

const ASKS = [
  { kind: "repeat", en: "Repeat please", zh: "请再说一遍" },
  { kind: "slower", en: "Slower please", zh: "请说慢一点" },
  { kind: "wait", en: "One moment", zh: "请等一下" },
] as const;

/** One tap asks the other person to repeat, slow down or wait; it shows on their screen. */
function Asks({ callId, zh, onAsked, sendCue = api.sendCue }: { callId: string; zh: boolean; onAsked: (kind: Cue["kind"]) => void; sendCue?: CallScreenProps["sendCue"] }) {
  const [sent, setSent] = useState<Cue["kind"] | null>(null);
  const [busy, setBusy] = useState(false);
  async function send(kind: Cue["kind"]) {
    if (busy) return;
    setBusy(true);
    try {
      await sendCue(callId, kind);
      setSent(kind);
      onAsked(kind);
      setTimeout(() => setSent(null), 2500);
    } catch {
      /* rate-limited or ended: nothing to do */
    } finally {
      setTimeout(() => setBusy(false), 2000);
    }
  }
  return (
    <div className={styles.asks} role="group" aria-label={zh ? "快速请求" : "Quick asks"}>
      {ASKS.map((a) => (
        <button key={a.kind} type="button" onClick={() => void send(a.kind)} disabled={busy && sent !== a.kind} data-testid={`cue-${a.kind}`}>
          {sent === a.kind && <Check aria-hidden className="size-4" />}
          {sent === a.kind ? (zh ? "已请求" : "Asked") : zh ? a.zh : a.en}
        </button>
      ))}
    </div>
  );
}

function LiveBody(p: CallScreenProps & { captionsOn: boolean }) {
  const { call, zh, media } = p;
  const t = (en: string, cn: string) => (zh ? cn : en);
  const it = media.interpreter;
  const [consentBusy, setConsentBusy] = useState(false);
  const [consentErr, setConsentErr] = useState<string | null>(null);
  const [volumeOpen, setVolumeOpen] = useState(false);
  const mine = call.caller.id === p.myId ? call.caller : call.callee;
  const other = call.caller.id === p.myId ? call.callee : call.caller;
  const role = mine.role === "patient" ? "patient" : "staff";
  const myConsent = role === "patient" ? call.patient_consent : call.staff_consent;
  const otherConsent = role === "patient" ? call.staff_consent : call.patient_consent;
  const onConsent = p.onConsent;

  async function setConsent(v: boolean) {
    setConsentBusy(true);
    setConsentErr(null);
    try {
      await onConsent(v);
    } catch {
      setConsentErr(t("Couldn't change captions. Please try again.", "无法更改字幕，请再试一次。"));
    } finally {
      setConsentBusy(false);
    }
  }

  const nudge = useListenNudge({
    segments: p.segments,
    myId: p.myId,
    lang: p.lang,
    eligible: call.status === "active" && p.captionsOn && it.available && !it.enabled && !it.busy,
  });
  const listen = (on: boolean) => {
    media.unlockAudio();
    void it.setEnabled(on);
    if (on) nudge.accept();
  };

  // What Kiro is doing, for the small Kiro between you.
  const lastOther = [...p.segments].reverse().find((s) => s.speaker?.id !== p.myId && s.state !== "gap" && s.state !== "failed");
  const translating = !!lastOther && lastOther.state !== "partial" && isTranslating(lastOther, p.lang);
  const hearing = p.segments.length > 0 && p.segments[p.segments.length - 1].state === "partial";
  const reading = it.enabled && it.speaking;
  const orbState = reading ? "speaking" : translating ? "thinking" : p.captionsOn && hearing ? "listening" : "idle";
  const bridgeText = !p.captionsOn
    ? t("Kiro is paused while captions are off", "字幕关闭时，Kiro 会暂停")
    : reading
      ? t("Kiro is reading this to you", "Kiro 正在读给您听")
      : it.enabled && !it.active
        ? t("Kiro is getting ready to read…", "Kiro 正在准备读给您听…")
        : translating
          ? t("Kiro is translating…", "Kiro 正在翻译…")
          : t("Kiro is captioning", "Kiro 正在显示字幕");
  const level = it.level;
  const readSignal = useCallback(() => {
    const v = level();
    return { level: v, low: v * 0.8, mid: v * 0.5, high: v * 0.25, microphone: 0 };
  }, [level]);
  const noLight = useRef<HTMLDivElement>(null);
  const nearest = VOLUME_STEPS.reduce((a, b) => (Math.abs(b.v - it.originalVolume) < Math.abs(a.v - it.originalVolume) ? b : a));

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2">
      {media.micError && (
        <div className="rounded-2xl bg-warn-soft px-4 py-3 text-[16px] text-ink" role="alert">
          <p className="font-semibold">{t("Your microphone is off", "麦克风没有打开")}</p>
          <p className="text-ink-2">
            {media.micError === "denied"
              ? t("Allow the microphone in your browser so your nurse can hear you.", "请在浏览器里允许使用麦克风，护士才能听到您。")
              : t("No microphone was found. You can still type in the chat.", "没有找到麦克风。您仍可以在聊天里打字。")}
          </p>
        </div>
      )}
      {media.mediaError && (
        <p className="rounded-2xl bg-danger-soft px-4 py-3 text-[16px] text-ink" role="alert">
          {t("The sound couldn't connect. You can end the call and try again.", "声音无法接通。您可以挂断后再试。")}
        </p>
      )}
      {p.incomingCue && (
        <p className="anim-in rounded-2xl bg-[#efe3fb] px-4 py-3 text-center text-[17px] font-medium text-[#201528]" role="status" data-testid="cue-toast" data-kind={p.incomingCue.kind}>
          {other.display_name}: {zh ? CUE_TEXT[p.incomingCue.kind].zh : CUE_TEXT[p.incomingCue.kind].en}
        </p>
      )}

      {p.captionsOn ? (
        <div className="flex justify-center">
          <span className={styles.pill} data-testid="captions-on">
            <span aria-hidden className={styles.cc}>CC</span>
            <span className="truncate">{t("Captions on · audio not saved", "字幕已开 · 不录音")}</span>
            {myConsent && (
              <button type="button" onClick={() => void setConsent(false)} disabled={consentBusy} data-testid="caption-consent-off">
                {t("Turn off", "关闭")}
              </button>
            )}
          </span>
        </div>
      ) : (
        <section className="rounded-2xl bg-surface p-4 ring-1 ring-line" aria-label={t("Captions", "字幕")}>
          <Switch
            size="lg"
            labelPosition="start"
            checked={!!myConsent}
            disabled={consentBusy || (!p.captionsAllowed && !myConsent)}
            testId="caption-consent"
            onChange={(v) => void setConsent(v)}
            label={
              <span className="inline-flex items-center gap-2">
                <CaptionsIcon aria-hidden className="size-5" />
                {t("Captions and translation", "字幕和翻译")}
              </span>
            }
            description={
              <span className="text-[15px] text-ink-2">
                {!p.captionsAllowed
                  ? t("Not available for this call. You can keep talking.", "本次通话不支持字幕。通话照常进行。")
                  : myConsent && !otherConsent
                    ? otherConsent === false
                      ? t(`${other.display_name} turned captions off.`, `${other.display_name}关闭了字幕。`)
                      : t(`Starts when ${other.display_name} turns it on too.`, `${other.display_name}也打开后就会开始。`)
                    : t("If you both agree, AI processes your voices. Kiro saves captions, not audio. Check important details together.", "双方同意后，AI 会处理通话语音。Kiro 只保存字幕，不保存录音。请一起核对重要信息。")}
              </span>
            }
          />
        </section>
      )}
      {consentErr && <p className="text-center text-[15px] text-danger" role="alert">{consentErr}</p>}

      {(p.captionsOn || it.enabled) && (
        <div className={styles.bridge} data-testid="kiro-bridge">
          <CallOrb mini compact state={orbState} readSignal={readSignal} reflectedLight={noLight} label={bridgeText} testId="interpreter-avatar" />
          <span>{bridgeText}</span>
          {it.enabled && (
            <button
              type="button"
              className={styles.chip}
              aria-expanded={volumeOpen}
              onClick={() => setVolumeOpen((v) => !v)}
              data-testid="original-volume-toggle"
            >
              {nearest.v === 0 ? <VolumeX aria-hidden className="size-4" /> : nearest.v < 0.4 ? <Volume1 aria-hidden className="size-4" /> : <Volume2 aria-hidden className="size-4" />}
              {t(`Their voice: ${nearest.en.toLowerCase()}`, `原声：${nearest.zh}`)}
            </button>
          )}
        </div>
      )}
      {it.enabled && volumeOpen && (
        <div className="anim-in">
          <SegmentedControl
            size="lg"
            fullWidth
            aria-label={t(`${other.display_name}'s own voice volume`, `${other.display_name}原声的音量`)}
            value={nearest.value}
            onChange={(v) => it.setOriginalVolume(Number(v))}
            options={VOLUME_STEPS.map((s) => ({ value: s.value, label: zh ? s.zh : s.en }))}
          />
        </div>
      )}
      {it.error && <p className="text-center text-[15px] text-danger" role="alert">{t("Couldn't change this. Please try again.", "没有成功，请再试一次。")}</p>}

      {p.captionsOn || p.segments.length > 0 ? (
        <CallCaptions segments={p.segments} myId={p.myId} otherName={other.display_name} zh={zh} lang={p.lang} reading={reading} squeezed={nudge.open} />
      ) : (
        <div className="flex-1" />
      )}

      <div className="flex flex-col gap-2">
        {nudge.open && (
          <div className={styles.nudge} role="dialog" aria-labelledby="listen-nudge-title" data-testid="listen-nudge">
            <span aria-hidden className={styles.dot} />
            <b id="listen-nudge-title">{t("Hard to follow?", "听不太清楚？")}</b>
            <p>
              {t(
                `Kiro can read ${other.display_name}'s words in your language using an AI voice.`,
                `Kiro 可以用 AI 合成的声音，以您的语言读出${other.display_name}说的话。`,
              )}
            </p>
            <div className={styles.nudgeActions}>
              <button type="button" className={styles.dawnButton} onClick={() => listen(true)} data-testid="listen-nudge-on">
                {t("Turn on Listen to Kiro", "打开“听 Kiro 说”")}
              </button>
              <button type="button" className="hover:bg-white/5" onClick={nudge.dismiss} data-testid="listen-nudge-later">
                {t("Not now", "先不用")}
              </button>
            </div>
          </div>
        )}
        {call.status === "active" && <Asks callId={call.id} zh={zh} sendCue={p.sendCue} onAsked={(k) => k !== "wait" && nudge.asked()} />}
      </div>

      <div className="safe-bottom flex justify-center gap-6 pt-2 pb-5">
        <RoundAction
          label={media.muted ? t("Unmute", "取消静音") : t("Mute", "静音")}
          tone={media.muted ? "on" : "plain"}
          pressed={media.muted}
          onClick={media.toggleMute}
          disabled={media.mediaState !== "connected" || !!media.micError}
          testId="mute"
          icon={media.muted ? <MicOff /> : <Mic />}
          extra={<span aria-hidden className={styles.micRing} />}
        />
        {myConsent && otherConsent && media.mediaState === "connected" && !media.muted && (
          <RoundAction
            label={t("Done speaking", "说完了")}
            tone="on"
            onClick={media.commitTurn}
            testId="done-speaking"
            icon={<SendHorizontal />}
          />
        )}
        {it.available && (
          <RoundAction
            label={t("Listen to Kiro", "听 Kiro 说")}
            tone="plain"
            pressed={it.enabled}
            onClick={() => listen(!it.enabled)}
            disabled={it.busy}
            testId="hear-kiro"
            className={styles.listen}
            icon={<span aria-hidden className={styles.dot} />}
          />
        )}
        <RoundAction label={t("End", "挂断")} tone="end" onClick={p.onEnd} loading={p.busy} testId="end-call" icon={<PhoneOff />} />
      </div>
    </div>
  );
}

const VOLUME_STEPS = [
  { value: "0", v: 0, en: "Off", zh: "关" },
  { value: "0.2", v: 0.2, en: "Low", zh: "小" },
  { value: "0.5", v: 0.5, en: "Medium", zh: "中" },
] as const;

function isTranslating(s: TranscriptSegment, lang: string) {
  const tr = s.translation;
  return !!tr && tr.status === "pending" && tr.target_language === lang && tr.target_language !== s.language;
}

// ------------------------------------------------------------------------------------------------ captions

/** Wraps uncertain spans in a subtle dotted underline (no banners, no percentages). */
function Marked({ text, spans }: { text: string; spans: string[] }) {
  const parts = useMemo(() => {
    const ss = spans.filter((s) => s && text.includes(s));
    if (!ss.length) return [{ s: text, u: false }];
    const re = new RegExp(`(${ss.map((s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`, "g");
    return text.split(re).filter(Boolean).map((s) => ({ s, u: ss.includes(s) }));
  }, [text, spans]);
  return (
    <>
      {parts.map((x, i) =>
        x.u ? (
          <span key={i} className="underline decoration-muted decoration-dotted decoration-2 underline-offset-4" data-uncertain="">
            {x.s}
          </span>
        ) : (
          <span key={i}>{x.s}</span>
        ),
      )}
    </>
  );
}

function CallCaptions({
  segments,
  myId,
  otherName,
  zh,
  lang,
  reading,
  squeezed = false,
}: {
  segments: TranscriptSegment[];
  myId: string;
  otherName: string;
  zh: boolean;
  lang: string;
  /** Kiro is reading the latest translated line aloud. */
  reading: boolean;
  /** Something below took space (the Listen offer): keep the newest line in view. */
  squeezed?: boolean;
}) {
  const t = (en: string, cn: string) => (zh ? cn : en);
  const [open, setOpen] = useState<ReadonlySet<string>>(() => new Set());
  const pin = useMemo(() => [segments, squeezed], [segments, squeezed]);
  const ref = useStickyScroll<HTMLDivElement>(pin);
  const name = useMemo(() => (s: TranscriptSegment) => (s.speaker?.id === myId ? t("You", "您") : otherName), [myId, otherName, zh]); // eslint-disable-line react-hooks/exhaustive-deps
  const trOf = (s: TranscriptSegment) =>
    s.translation?.status === "ready" && s.translation.target_language === lang && s.translation.text && s.translation.text !== s.text ? s.translation.text : null;
  // The newest finished line from the other person is the large one; older lines step back.
  const latest = [...segments].reverse().find((s) => s.speaker?.id !== myId && (s.state === "final" || s.state === "corrected"))?.id;
  const anyTranslated = segments.some((s) => s.speaker?.id !== myId && s.state !== "partial" && trOf(s));
  const toggle = (id: string) =>
    setOpen((cur) => {
      const next = new Set(cur);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  return (
    <section className="flex min-h-0 flex-1 flex-col" aria-label={t("Captions", "字幕")}>
      <FinalCaptionAnnouncer segments={segments} speakerName={name} />
      <div ref={ref} className={cx("scroll-quiet min-h-0 flex-1 overflow-y-auto pt-4", styles.captions)} data-testid="captions" tabIndex={0} role="log" aria-label={t("Captions", "字幕")}>
        {segments.length === 0 ? (
          <p className="py-8 text-center text-[17px] text-muted">{t("Words will appear here as you talk.", "说话时，文字会显示在这里。")}</p>
        ) : (
          <ol className="flex flex-col gap-4 pb-2">
            {segments.map((s) => {
              if (s.state === "gap" || s.state === "failed")
                return (
                  <li key={s.id}>
                    <GapMarker zh={zh} />
                  </li>
                );
              const me = s.speaker?.id === myId;
              if (s.state === "partial" && !s.text.trim()) return null;
              const trText = me || s.state === "partial" ? null : trOf(s);
              const showOriginal = open.has(s.id);
              const text = trText ?? s.text;
              const spans = trText ? (s.translation?.uncertain_spans ?? []) : [];
              const uncertain = s.uncertainty_reasons.length > 0 && !spans.length;
              const pending = !me && s.state !== "partial" && isTranslating(s, lang);
              const said = (
                <span
                  lang={trText ? s.translation!.target_language : s.language}
                  className={cx(styles.said, "block", uncertain && "underline decoration-muted decoration-dotted decoration-2 underline-offset-4")}
                  data-uncertain={uncertain || undefined}
                >
                  {s.text || trText ? <Marked text={text || "…"} spans={spans} /> : "…"}
                </span>
              );
              return (
                <li
                  key={s.id}
                  data-testid="caption"
                  data-state={s.state}
                  data-speaker={me ? "me" : "other"}
                  data-old={!me && s.state !== "partial" && s.id !== latest ? "" : undefined}
                  data-pending={pending || undefined}
                  data-reading={reading && s.id === latest && trText ? "" : undefined}
                  className={styles.line}
                >
                  <span className={styles.who}>{name(s)}</span>
                  {trText ? (
                    <button type="button" className={cx(styles.tap, "text-left")} aria-expanded={showOriginal} onClick={() => toggle(s.id)}>
                      {said}
                      {showOriginal && (
                        <span className={cx(styles.original, "mt-1 block")} lang={s.language}>
                          {t("Original: ", "原文：")}
                          {s.text}
                        </span>
                      )}
                    </button>
                  ) : (
                    said
                  )}
                  {pending && <span className={styles.note}>{t("Translating…", "正在翻译…")}</span>}
                </li>
              );
            })}
          </ol>
        )}
        {anyTranslated && open.size === 0 && (
          <p className="pt-2 pb-1 text-center text-[14px] text-muted">{t("Tap a line to see the original words", "点一下句子，可以看原文")}</p>
        )}
      </div>
    </section>
  );
}

// ------------------------------------------------------------------------------------------------ unanswered

function Unanswered(p: CallScreenProps) {
  const { call, zh } = p;
  const t = (en: string, cn: string) => (zh ? cn : en);
  const copy = unansweredCopy(call.status, call.end_reason, zh);
  return (
    <div className="flex flex-1 flex-col items-center text-center" data-testid="call-unanswered" data-reason={call.end_reason ?? call.status}>
      <p className="text-[22px] font-semibold text-ink">{copy.title}</p>
      <p className="mx-auto mt-2 max-w-sm text-[18px] leading-relaxed text-ink-2">{copy.body}</p>
      <div className="safe-bottom mt-auto flex w-full max-w-sm flex-col gap-3 pb-8 pt-6">
        {p.callbackState === "sent" && (
          <p className="mb-1 text-[16px] text-ink-2" role="status">
            {t("Sent. Your nurse will call you back when they can.", "已发送。护士有空时会给您回电。")}
          </p>
        )}
        {p.callbackState === "error" && <p className="text-[16px] text-danger">{t("Couldn't send. Please try again.", "没有发送成功，请再试一次。")}</p>}
        <Button size="xl" variant="primary" onClick={p.onLeaveMessage} icon={<MessageSquareText aria-hidden />} data-testid="leave-message">
          {t("Leave a message", "留言")}
        </Button>
        <Button
          size="xl"
          variant="secondary"
          onClick={p.onRequestCallback}
          loading={p.callbackState === "sending"}
          disabled={p.callbackState === "sent"}
          icon={p.callbackState === "sent" ? <Check aria-hidden /> : <PhoneCall aria-hidden />}
          data-testid="request-callback"
        >
          {p.callbackState === "sent" ? t("Callback requested", "已请求回电") : t("Ask for a call back", "请护士回电")}
        </Button>
        <Button size="lg" variant="ghost" onClick={p.onClose} data-testid="close-call">
          {t("Back to messages", "返回消息")}
        </Button>
      </div>
    </div>
  );
}
