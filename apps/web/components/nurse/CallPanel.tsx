"use client";
// Staff keep their own consent, captions and interpreter controls while sharing the patient call design.
import { Captions as CaptionsIcon, Mic, MicOff, Minimize2, PhoneOff, Phone, SendHorizontal, Volume1, Volume2, VolumeX } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type RefObject } from "react";
import type { Call, TranscriptSegment } from "@kiro/contracts";
import { api } from "@/lib/api";
import type { CallMedia } from "@/lib/call";
import { languageName, personName } from "@/lib/format";
import type { Cue } from "@/lib/store";
import { CueToast, FinalCaptionAnnouncer, GapMarker, useReportShown, useStickyScroll } from "../Captions";
import { useListenNudge, useVoiceGlow } from "../callAssist";
import { KiroAvatar } from "../brand/KiroAvatar";
import { Portrait, RoundAction, StateLine } from "../HumanCallControls";
import { CallOrb } from "../patient/CallOrb";
import styles from "../patient/HumanCall.module.css";
import scene from "./StaffCall.module.css";
import { IconButton, Popover, Switch, TranslatedToggle, cx } from "../ui";
import { Marked } from "./Marked";
import { CallBrief } from "./call/CallBrief";
import { captionChecks } from "@/lib/callChecks";
import { CallKiro } from "./call/CallKiro";
import panels from "./call/CallPanels.module.css";
import type { CallPanelData } from "./call/useCallPanelData";

function useModal(open: boolean, ref: RefObject<HTMLDialogElement | null>) {
  useLayoutEffect(() => {
    const dialog = ref.current;
    if (!dialog || !open) return;
    dialog.showModal();
    return () => dialog.close();
  }, [open, ref]);
}

export function IncomingCalls({ calls, onAccept, onDecline, busy, error }: {
  calls: Call[];
  onAccept: (call: Call) => void;
  onDecline: (call: Call) => void;
  busy: boolean;
  error?: string | null;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const call = calls.find((item) => item.id === selected) ?? calls[0];
  useModal(!!call, ref);
  if (!call) return null;
  const name = personName(call.caller.display_name);
  return (
    <dialog ref={ref} className={cx(styles.call, scene.dialog)} aria-label={`Incoming call from ${name}`}
      onCancel={(event) => event.preventDefault()}>
      <div aria-hidden className={styles.aura} />
      <div className={cx(scene.frame, scene.ringing)} data-testid="incoming-call">
        <header className={styles.person}>
          <Portrait name={name} big ringing waiting={false} />
          <h2 className={styles.name} tabIndex={-1} autoFocus data-testid="incoming-caller">{name}</h2>
          <p className="mt-2 text-muted">Incoming call · {languageName(call.patient_language)}</p>
        </header>
        {calls.length > 1 && (
          <nav className="mx-auto mt-5 flex flex-wrap justify-center gap-2" aria-label="Incoming callers">
            {calls.map((item) => (
              <button key={item.id} className={styles.chip} aria-pressed={item.id === call.id}
                onClick={() => setSelected(item.id)}>{personName(item.caller.display_name)}</button>
            ))}
          </nav>
        )}
        {error && <p className={scene.error} role="alert">{error}</p>}
        <footer className={scene.actions}>
          <RoundAction label="Decline" tone="end" onClick={() => onDecline(call)} disabled={busy} testId="decline-call" icon={<PhoneOff />} />
          <RoundAction label="Accept" tone="answer" onClick={() => onAccept(call)} disabled={busy} testId="accept-call" icon={<Phone />} />
        </footer>
      </div>
    </dialog>
  );
}

function useElapsed(from: string | null | undefined) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);
  return from ? Math.max(0, Math.floor((now - new Date(from).getTime()) / 1000)) : 0;
}

function VolumeControl({ value, onChange }: { value: number; onChange: (v: number) => void }) {
  const Icon = value === 0 ? VolumeX : value < 0.5 ? Volume1 : Volume2;
  return (
    <Popover
      align="end"
      side="bottom"
      label="Original voice volume"
      className="w-64 p-3"
      trigger={(p) => (
        <IconButton {...p} label="Original voice volume" size="md" variant="ghost" data-testid="original-volume">
          <Icon aria-hidden />
        </IconButton>
      )}
    >
      <label className="block">
        <span className="flex items-center justify-between text-caption font-medium text-ink-2">
          Original voice
          <span className="nums text-muted">{Math.round(value * 100)}%</span>
        </span>
        <input
          type="range"
          min={0}
          max={100}
          step={5}
          value={Math.round(value * 100)}
          onChange={(e) => onChange(Number(e.target.value) / 100)}
          className="mt-2 w-full accent-[var(--color-accent)]"
          aria-label="Original voice volume"
        />
        <span className="mt-1 block text-[12px] text-muted">Quieter while Kiro interprets. Set to 0 to hear only Kiro.</span>
      </label>
    </Popover>
  );
}

export function LiveCall({
  call,
  myId,
  media,
  segments,
  onEnd,
  onCancel,
  onCallUpdate,
  busy,
  elsewhere,
  incomingCue,
  error,
  panelData,
  captionsAllowed = true,
  onConsent,
}: {
  call: Call;
  myId: string;
  media: CallMedia;
  segments: TranscriptSegment[];
  onEnd: () => void;
  onCancel: () => void;
  onCallUpdate: (c: Call) => void;
  busy: boolean;
  /** the call belongs to another conversation than the one on screen */
  elsewhere?: boolean;
  /** the patient's latest "repeat / slower / one moment" tap, shown until it goes stale */
  incomingCue?: Cue | null;
  error?: string | null;
  /** The Brief and Kiro panels beside the call (wide screens) or as sheets (narrow). */
  panelData?: CallPanelData | null;
  captionsAllowed?: boolean;
  /** Defaults to the API; the design demo passes its own. */
  onConsent?: (on: boolean) => Promise<Call>;
}) {
  const patient = call.caller.role === "patient" ? call.caller : call.callee;
  const name = personName(patient.display_name);
  const iAmCaller = call.caller.id === myId;
  const elapsed = useElapsed(call.active_at);
  const [consentErr, setConsentErr] = useState<string | null>(null);
  const reconnecting = call.status === "reconnecting" || media.mediaState === "reconnecting";
  const dropped = call.status !== "ringing" && (media.mediaState === "disconnected" || media.mediaState === "failed");
  const state =
    call.status === "ringing"
      ? "ringing"
      : dropped
        ? "dropped"
        : reconnecting
          ? "reconnecting"
          : call.status === "active" && media.mediaState === "connected"
            ? "connected"
            : "connecting";
  const stateText = {
    ringing: iAmCaller ? `Calling ${name}…` : "Ringing…",
    reconnecting: "Reconnecting…",
    connected: `${Math.floor(elapsed / 60)}:${String(elapsed % 60).padStart(2, "0")}`,
    connecting: "Connecting…",
    dropped: "Audio disconnected",
  }[state];
  const captionsOn = !!call.patient_consent && !!call.staff_consent;
  const ip = media.interpreter;
  const [minimized, setMinimized] = useState(false);
  useReportShown(call.id, segments, myId, !minimized && call.status !== "ringing" && captionsOn);
  const [consentBusy, setConsentBusy] = useState(false);
  const glowRef = useRef<HTMLDialogElement>(null);
  useModal(!minimized, glowRef);
  useVoiceGlow(glowRef, media.voiceLevels.other, media.voiceLevels.mine);
  const reflectedLight = useRef<HTMLDivElement>(null);
  const readSignal = useCallback(() => {
    const level = ip.speaking ? ip.level() : 0;
    return { level, low: level * 0.8, mid: level * 0.5, high: level * 0.25, microphone: 0 };
  }, [ip.level, ip.speaking]);
  const nudge = useListenNudge({
    segments,
    myId,
    lang: "en",
    eligible: call.status === "active" && captionsOn && ip.available && !ip.enabled && !ip.busy,
  });

  const ringing = state === "ringing";
  const returnButton = useRef<HTMLButtonElement>(null);
  useLayoutEffect(() => {
    if (minimized) returnButton.current?.focus();
  }, [minimized]);

  function toggleInterpreter() {
    media.unlockAudio();
    if (!ip.enabled) nudge.accept();
    void ip.setEnabled(!ip.enabled);
  }

  // Side panels: beside the call on wide screens, sheets opened from an edge tab below 1280px.
  const [sheet, setSheet] = useState<null | "brief" | "kiro">(null);
  const [checked, setChecked] = useState<ReadonlySet<string>>(() => new Set()); // lines the nurse confirmed by asking again
  const checks = useMemo(() => captionChecks(segments, myId).filter((c) => !checked.has(c.segment.id)), [segments, myId, checked]);
  const showPanels = !!panelData && !ringing;
  const kiroCount = checks.length + (panelData?.suggestions.filter((x) => x.status === "pending").length ?? 0);
  // Keyboard: opening a sheet moves focus into it; closing returns focus to its tab, unless focus already went
  // somewhere on purpose (a check jumps to its caption line).
  const lastSheet = useRef<typeof sheet>(null);
  useEffect(() => {
    const root = glowRef.current;
    if (!root) return;
    if (sheet) root.querySelector<HTMLElement>(`[data-testid="call-${sheet}"]`)?.focus({ preventScroll: true });
    else if (lastSheet.current) {
      const a = document.activeElement;
      if (!a || a === document.body || !root.contains(a) || a.closest("aside"))
        root.querySelector<HTMLElement>(`[data-testid="open-call-${lastSheet.current}"]`)?.focus({ preventScroll: true });
    }
    lastSheet.current = sheet;
  }, [sheet]);
  const jumpTo = useCallback((segmentId: string) => {
    setSheet(null);
    const el = glowRef.current?.querySelector<HTMLElement>(`[data-seg="${CSS.escape(segmentId)}"]`);
    if (!el) return;
    el.scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    el.classList.remove(panels.target);
    void el.offsetWidth; // restart the highlight when the same line is chosen twice
    el.classList.add(panels.target);
    el.querySelector<HTMLElement>("button")?.focus({ preventScroll: true });
  }, []);

  return (
    <>
      <dialog ref={glowRef} className={cx(styles.call, scene.dialog)} aria-label={`Call with ${name}`}
        data-testid="staff-call-panel" data-call-state={call.status}
        onCancel={(event) => { event.preventDefault(); if (sheet) setSheet(null); else setMinimized(true); }}>
        <div aria-hidden className={styles.aura} />
        <div className={panels.stage} data-panels={showPanels || undefined}>
        {showPanels && panelData && (
          <CallBrief patientName={panelData.patientName} staffCalled={call.caller.role !== "patient"} reason={panelData.reason} ctx={panelData.ctx} wellbeing={panelData.wellbeing}
            open={sheet === "brief"} onClose={() => setSheet(null)} />
        )}
        <div className={cx(scene.frame, ringing && scene.ringing)}>
          <button type="button" aria-label="Minimize call" data-testid="minimize-call"
            className={scene.minimize} onClick={() => setMinimized(true)}><Minimize2 aria-hidden size={20} /></button>
          <header className={styles.person}>
            <Portrait name={name} big={ringing} ringing={ringing} waiting={state === "connecting" || reconnecting} />
            <h2 className={cx(styles.name, "outline-none")} tabIndex={-1} autoFocus>{elsewhere ? `On a call with ${name}` : name}</h2>
            <div className="mt-1"><StateLine stateKey={state} label={stateText} big={ringing} /></div>
          </header>
          {(error || media.micError || media.mediaError || ip.error) && (
            <div className={scene.error} role="alert">
              {error && <p>{error}</p>}
              {media.micError ? <p>Your microphone is unavailable. The patient can’t hear you.</p>
                : media.mediaError && <p>Audio couldn't connect. Try ending and calling again.</p>}
              {ip.error && <p>{ip.error}</p>}
            </div>
          )}
          {!ringing && (
            <div className={scene.body}>
              <section className={scene.consent} aria-label="Transcription consent">
                <Switch checked={!!call.staff_consent} testId="staff-caption-consent" disabled={consentBusy || (!captionsAllowed && !call.staff_consent)}
                  size="md" labelPosition="start"
                  label={<span className="inline-flex items-center gap-2"><CaptionsIcon aria-hidden className="size-5" />Live captions</span>}
                  description={<span data-testid="caption-state">{!captionsAllowed ? "Not available for this call" : captionsOn
                    ? "On for both of you · audio is not saved"
                    : call.staff_consent
                      ? call.patient_consent === false ? `${name} turned captions off` : `Waiting for ${name} to turn captions on`
                      : `${call.patient_consent ? `${name} has turned captions on` : "Off"}. If you both agree, AI processes speech. Kiro saves captions, not audio.`}</span>}
                  onChange={async (v) => {
                    setConsentBusy(true);
                    setConsentErr(null);
                    try { onCallUpdate(await (onConsent ? onConsent(v) : api.consent(call.id, v))); }
                    catch (e) { setConsentErr(e instanceof Error ? e.message : "Couldn't change captions"); }
                    finally { setConsentBusy(false); }
                  }}
                />
                {ip.enabled && ip.waitingForCaptions && <p className="mt-1 text-caption text-muted">Kiro interprets once captions are on.</p>}
                {consentErr && <p className={scene.error} role="alert">{consentErr}</p>}
              </section>
              {(captionsOn || ip.enabled) && (
                <div className={styles.bridge}>
                  {!minimized && <CallOrb mini compact state={ip.speaking ? "speaking" : ip.enabled && !ip.active ? "thinking" : "idle"}
                    readSignal={readSignal} reflectedLight={reflectedLight} label="Kiro interpreter" testId="interpreter-avatar" />}
                  <span data-testid={ip.speaking ? "kiro-speaking" : undefined}>{ip.speaking ? "Kiro is speaking" : captionsOn ? "Kiro is captioning" : "Kiro is paused"}</span>
                  {ip.enabled && <VolumeControl value={ip.originalVolume} onChange={ip.setOriginalVolume} />}
                </div>
              )}
              {incomingCue && <CueToast cue={incomingCue} who={name} />}
              {nudge.open && (
                <div className={styles.nudge} role="status" data-testid="hear-kiro-nudge">
                  <KiroAvatar size={30} state="idle" />
                  <p>{name} speaks another language. Hear Kiro can read their words to you in English.</p>
                  <div className={styles.nudgeActions}>
                    <button type="button" className={styles.dawnButton} onClick={toggleInterpreter} data-testid="hear-kiro-nudge-on">Turn on Hear Kiro</button>
                    <button type="button" onClick={nudge.dismiss} data-testid="hear-kiro-nudge-later">Not now</button>
                  </div>
                </div>
              )}
              {(captionsOn || segments.length > 0) && <StaffCaptions segments={segments} myId={myId} patientName={name} />}
            </div>
          )}
          <footer className={scene.actions}>
            {!ringing && (
              <>
                <RoundAction label={media.muted ? "Unmute" : "Mute"} tone={media.muted ? "on" : "plain"} pressed={media.muted}
                  onClick={media.toggleMute} disabled={media.mediaState !== "connected" || !!media.micError}
                  testId="mute" icon={media.muted ? <MicOff /> : <Mic />} extra={<span aria-hidden className={styles.micRing} />} />
                {captionsOn && media.mediaState === "connected" && !media.muted && (
                  <RoundAction label="Done speaking" tone="on" onClick={media.commitTurn} testId="done-speaking" icon={<SendHorizontal />} />
                )}
                {(ip.available || ip.enabled) && <RoundAction label="Hear Kiro" tone="plain" pressed={ip.enabled}
                  onClick={toggleInterpreter} disabled={ip.busy} testId="hear-kiro" className={styles.listen}
                  icon={<span aria-hidden className={styles.dot} />} />}
              </>
            )}
            {ringing && iAmCaller
              ? <RoundAction label="Cancel" tone="end" onClick={onCancel} loading={busy} testId="cancel-call" icon={<PhoneOff />} />
              : <RoundAction label="End" tone="end" onClick={onEnd} loading={busy} testId="end-call" icon={<PhoneOff />} />}
          </footer>
        </div>
        {showPanels && panelData && (
          <CallKiro callId={call.id} callStartedAt={call.created_at} patientName={panelData.patientName} checks={checks} insights={panelData.insights} suggestions={panelData.suggestions}
            canSchedule={panelData.canSchedule ?? !!panelData.sendSuggestion}
            onSuggestion={panelData.onSuggestion} sendSuggestion={panelData.sendSuggestion} dismissSuggestion={panelData.dismissSuggestion}
            onChecked={(id) => setChecked((d) => new Set(d).add(id))} onJump={jumpTo} open={sheet === "kiro"} onClose={() => setSheet(null)} />
        )}
        {showPanels && (
          <>
            {sheet && <div aria-hidden className={panels.scrim} onClick={() => setSheet(null)} />}
            <button type="button" className={cx(panels.handle, panels.left)} onClick={() => setSheet(sheet === "brief" ? null : "brief")}
              aria-expanded={sheet === "brief"} data-testid="open-call-brief">
              Brief
            </button>
            <button type="button" className={cx(panels.handle, panels.right)} onClick={() => setSheet(sheet === "kiro" ? null : "kiro")}
              aria-expanded={sheet === "kiro"} data-testid="open-call-kiro">
              <KiroAvatar size={20} state="idle" /> Kiro
              {kiroCount > 0 && <span key={kiroCount} className={panels.count}><span className="sr-only">, </span>{kiroCount}<span className="sr-only"> waiting</span></span>}
            </button>
          </>
        )}
        </div>
      </dialog>
      {minimized && <button type="button" ref={returnButton} data-testid="return-to-call" className={scene.resume}
        aria-label={`Return to call with ${name}`} onClick={() => setMinimized(false)}>
        <Phone aria-hidden size={17} /> <span>Return to call · {name}</span>
      </button>}
    </>
  );
}

export function StaffCaptions({ segments: all, myId, patientName }: { segments: TranscriptSegment[]; myId: string; patientName: string }) {
  const segments = useMemo(() => all.filter((s) => s.state !== "partial" || s.text.trim()), [all]);
  const tail = segments.length ? `${segments.length}:${segments[segments.length - 1].revision}:${segments[segments.length - 1].translation?.text?.length ?? 0}` : "0";
  const ref = useStickyScroll<HTMLDivElement>(tail);
  const name = useMemo(() => (s: TranscriptSegment) => (s.speaker?.id === myId ? "You" : personName(s.speaker?.display_name) || patientName), [myId, patientName]);
  return (
    <div className={scene.transcript}>
      <FinalCaptionAnnouncer segments={segments} speakerName={name} />
      <div ref={ref} className="scroll-quiet min-h-0 flex-1 overflow-y-auto px-2 py-4 sm:px-4" data-testid="staff-captions">
        {segments.length === 0 ? (
          <p className="py-6 text-center text-sm text-muted">Captions appear here as you talk.</p>
        ) : (
          <ol className="mx-auto flex max-w-[760px] flex-col gap-4">
            {segments.map((s) => (
              <CaptionRow key={s.id} s={s} name={name(s)} mine={s.speaker?.id === myId} />
            ))}
          </ol>
        )}
      </div>
    </div>
  );
}

function CaptionRow({ s, name, mine }: { s: TranscriptSegment; name: string; mine: boolean }) {
  const [orig, setOrig] = useState(false);
  if (s.state === "gap" || s.state === "failed")
    return (
      <li className="opacity-80">
        <GapMarker />
      </li>
    );
  const partial = s.state === "partial";
  const tr = s.translation?.text && !partial ? s.translation : null;
  // The nurse reads English: the patient's words translated; her own words as spoken.
  const useTr = !mine && !!tr && tr.target_language !== s.language;
  const showOriginal = !useTr || orig;
  const text = showOriginal ? s.text : tr!.text;
  const lang = showOriginal ? s.language : tr!.target_language;
  const uncertain = s.uncertainty_reasons.length > 0;
  return (
    <li data-testid="staff-caption" data-seg={s.id} data-state={s.state} className="grid grid-cols-[auto_1fr] gap-x-3">
      <span className={cx("mt-1 w-16 truncate text-caption font-medium", mine ? "text-muted" : "text-ink-2")}>{name}</span>
      <div className="min-w-0">
        <p lang={lang} className={cx("leading-snug", mine ? "text-[16px]" : "text-[20px] font-medium tracking-[-0.01em]", partial ? "text-muted" : mine ? "text-ink-2" : "text-ink")}>
          {text ? (
            <Marked text={text} spans={useTr && !orig ? s.translation?.uncertain_spans : null} whole={uncertain && showOriginal && !partial && !mine} />
          ) : (
            "…"
          )}
        </p>
        {!partial && !mine && s.language !== "en" && !tr && s.translation?.status !== "unavailable" && s.translation?.status !== "failed" && (
          <p className="anim-pulse mt-0.5 text-[12px] text-muted">Translating…</p>
        )}
        {useTr && (
          <TranslatedToggle className="mt-1" showingOriginal={orig} onToggle={() => setOrig((x) => !x)} />
        )}
      </div>
    </li>
  );
}
