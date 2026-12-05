"use client";
import { useEffect, useRef, useState } from "react";
import { Ellipsis, Mic, Play, Square } from "lucide-react";
import { FamilyAvatar } from "./FamilyAvatar";
import { Button, Dialog, IconButton, Notice, Switch } from "../ui";
import { ApiError } from "@/lib/api";
import { familyApi, type FamilyAgent, type UiText, type VoiceCapabilities } from "@/lib/family";
import { useOwnVoiceRecording, wavBase64 } from "@/lib/ownVoiceRecording";

/** Derive a compact waveform from the authorized preview, keeping only peak amplitudes. */
async function previewWaveform(audio: Blob) {
  const context = new AudioContext();
  try {
    const decoded = await context.decodeAudioData(await audio.arrayBuffer());
    const samples = decoded.getChannelData(0);
    const bars = 58;
    const stride = Math.max(1, Math.floor(samples.length / bars));
    const peaks = Array.from({ length: bars }, (_, index) => {
      let peak = 0;
      for (let i = index * stride; i < Math.min(samples.length, (index + 1) * stride); i += 4) {
        peak = Math.max(peak, Math.abs(samples[i]));
      }
      return peak;
    });
    const loudest = Math.max(0.001, ...peaks);
    return { peaks: peaks.map((peak) => Math.max(0.065, peak / loudest)), duration: decoded.duration };
  } finally {
    await context.close();
  }
}

export function VoiceStudio({
  agent,
  caps,
  t,
  zh,
  refresh,
  onManage,
}: {
  agent: FamilyAgent;
  caps: VoiceCapabilities | null;
  t: UiText;
  zh: boolean;
  refresh: () => Promise<void>;
  onManage: () => void;
}) {
  const [setup, setSetup] = useState(false);
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [localUrl, setLocalUrl] = useState("");
  const [previewed, setPreviewed] = useState(false);
  const [playing, setPlaying] = useState(false);
  const preview = useRef<HTMLAudioElement | null>(null);
  const previewUrl = useRef("");
  const generation = useRef(0);
  const rec = useOwnVoiceRecording();
  const [wave, setWave] = useState<Awaited<ReturnType<typeof previewWaveform>> | null>(null);
  const [elapsed, setElapsed] = useState(0);
  useEffect(() => {
    setWave(null);
    setElapsed(0);
  }, [agent.id, agent.voice_version, zh]);
  const ready = agent.voice_status === "ready";
  const paused = agent.voice_status === "paused";
  const enrolled = ready || paused;
  const needsPreview = paused && !agent.voice_can_resume && !previewed;
  const sampleVoice = agent.voice_kind === "sample";
  const fixture = enrolled ? sampleVoice : caps?.mode === "fixture";
  const matchingMode = sampleVoice
    ? caps?.mode === "fixture"
    : agent.voice_kind === "personal" && caps?.mode === "live";
  const unavailable = !caps || caps.mode === "unavailable" || (enrolled && !matchingMode);
  function stopPreview() {
    generation.current++;
    if (preview.current) {
      preview.current.onended = null;
      preview.current.onerror = null;
      preview.current.ontimeupdate = null;
      preview.current.pause();
      preview.current.removeAttribute("src");
      preview.current = null;
    }
    if (previewUrl.current) URL.revokeObjectURL(previewUrl.current);
    previewUrl.current = "";
  }
  useEffect(() => {
    setPreviewed(false);
    setPlaying(false);
    stopPreview();
    return stopPreview;
  }, [agent.id, agent.voice_version, agent.voice_status, zh, unavailable]);
  useEffect(() => {
    if (!rec.sample) {
      setLocalUrl("");
      return;
    }
    const url = URL.createObjectURL(rec.sample);
    setLocalUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [rec.sample]);
  function close() {
    rec.discard();
    setConsent(false);
    setSetup(false);
    setError("");
  }
  async function run(key: string, fn: () => Promise<unknown>) {
    setBusy(key);
    setError("");
    try {
      await fn();
      await refresh();
    } catch (e) {
      if (e instanceof ApiError && [404, 409].includes(e.status)) await refresh();
      setError(e instanceof Error ? e.message : t("Unable to update your voice.", "无法更新声音。"));
    } finally {
      setBusy("");
    }
  }
  async function play() {
    if (playing) {
      stopPreview();
      setPlaying(false);
      return;
    }
    setError("");
    setBusy("preview");
    const id = ++generation.current;
    try {
      const blob = await familyApi.preview(agent, zh ? "zh" : "en");
      if (id !== generation.current) return;
      void previewWaveform(blob)
        .then((value) => {
          if (id === generation.current) setWave(value);
        })
        .catch(() => {});
      setElapsed(0);
      const url = URL.createObjectURL(blob);
      previewUrl.current = url;
      const audio = new Audio(url);
      preview.current = audio;
      audio.ontimeupdate = () => setElapsed(audio.currentTime);
      audio.onended = () => {
        setPlaying(false);
        setPreviewed(true);
        stopPreview();
      };
      audio.onerror = () => {
        setPlaying(false);
        stopPreview();
        setError(t("Audio could not play. Try listening again.", "无法播放，请重试。"));
      };
      await audio.play();
      if (id === generation.current) setPlaying(true);
    } catch (e) {
      if (id === generation.current) {
        stopPreview();
        setPlaying(false);
        setError(e instanceof Error ? e.message : t("Preview unavailable.", "无法试听。"));
      }
    } finally {
      setBusy("");
    }
  }
  let status = t(
    "Add your voice when you’re ready. Text chat is available.",
    "您可随时添加自己的声音。现在可以进行文字聊天。",
  );
  if (agent.voice_status === "deleting")
    status = t("Voice deletion in progress. Text chat is available.", "声音正在删除中，仍可进行文字聊天。");
  else if (agent.voice_status === "enrolling")
    status = t("Preparing your voice preview…", "正在准备您的声音试听…");
  else if (enrolled && unavailable)
    status = sampleVoice
      ? t("This synthetic sample cannot play in the current setup.", "当前设置无法播放这个合成示例声音。")
      : t("Your personal voice is unavailable in the current setup.", "当前设置暂时无法使用您的个人声音。");
  else if (!agent.enabled)
    status = t("The companion is turned off for your family member.", "此助手已对您的家人停用。");
  else if (unavailable)
    status = t("Voice is unavailable. Your family member can still type.", "语音暂时不可用，家人仍可打字。");
  else if (ready)
    status = fixture
      ? t(
          "Synthetic sample voice. Family conversations use text.",
          "这是合成的示例声音。家人可通过文字与助手聊天。",
        )
      : t("Your family member can choose to hear your voice or type.", "家人可选择听您的声音，或打字聊天。");
  else if (paused)
    status = fixture
      ? t("Synthetic sample voice. Only you can preview it.", "这是合成的示例声音，暂时只有您可试听。")
      : t("Your voice is private until you enable it.", "启用之前，只有您可试听这个声音。");
  else if (fixture)
    status = t(
      "Try a synthetic voice sample. Your microphone stays off.",
      "可试听合成示例音频，您的麦克风会保持关闭。",
    );
  return (
    <div className="rounded-xl bg-sunken px-5 py-5 sm:p-6">
      <div className="flex items-start gap-3">
        <div className="shrink-0">
          <FamilyAvatar size={44} state={playing ? "speaking" : "idle"} />
        </div>
        <div className="min-w-0 flex-1 pt-0.5">
          <h3 className="break-words text-[20px] leading-snug font-semibold tracking-tight">{agent.name}</h3>
          <p className="mt-1 text-sm leading-relaxed text-muted">{status}</p>
        </div>
        <IconButton
          label={t("Companion settings", "助手设置")}
          aria-haspopup="dialog"
          className="-mt-1 -mr-1"
          onClick={(event) => {
            event.currentTarget.focus({ preventScroll: true });
            stopPreview();
            setPlaying(false);
            onManage();
          }}
        >
          <Ellipsis aria-hidden />
        </IconButton>
      </div>
      <div className="mt-5 grid gap-3">
        {ready || paused ? (
          <>
            <Button
              type="button"
              disabled={!!busy || unavailable}
              loading={busy === "preview"}
              onClick={() => void play()}
              className="min-h-12 w-full justify-start overflow-hidden rounded-lg px-3.5"
              icon={playing ? <Square aria-hidden /> : <Play aria-hidden />}
            >
              <span className="shrink-0">
                {playing ? t("Stop audio", "停止播放") : t("Listen to preview", "试听声音")}
              </span>
              {wave && (
                <span
                  aria-hidden
                  className="ml-auto flex h-8 min-w-0 max-w-36 flex-1 items-center justify-end gap-px"
                >
                  {wave.peaks.map((height, i) => (
                    <span
                      key={i}
                      className={`min-w-0 flex-1 rounded-full ${i / wave.peaks.length <= elapsed / wave.duration ? "bg-accent" : "bg-line-strong"}`}
                      style={{ height: height * 95 + "%" }}
                    />
                  ))}
                </span>
              )}
            </Button>
            <Switch
              checked={ready}
              labelPosition="start"
              disabled={!!busy || needsPreview || (paused && unavailable)}
              label={
                fixture ? t("Enable sample voice", "启用示例声音") : t("Enable family voice", "启用家属声音")
              }
              size="md"
              onChange={() => {
                stopPreview();
                setPlaying(false);
                void run("state", () => familyApi.voiceAction(agent, ready ? "pause" : "resume"));
              }}
            />
          </>
        ) : (
          <Button
            type="button"
            variant="primary"
            icon={<Mic aria-hidden />}
            disabled={
              unavailable || !!busy || agent.voice_status === "deleting" || agent.voice_status === "enrolling"
            }
            onClick={() => setSetup(true)}
          >
            {fixture ? t("Set up sample preview", "设置示例试听") : t("Set up voice", "设置声音")}
          </Button>
        )}
      </div>
      {needsPreview && !unavailable && (
        <p className="mt-3 text-caption text-muted">
          {t("Listen to the full preview before enabling this voice.", "请先听完整段试听，再启用声音。")}
        </p>
      )}
      {error && !setup && (
        <p role="alert" className="mt-3 text-danger">
          {error}
        </p>
      )}
      <Dialog
        open={setup}
        onClose={close}
        dismissible={!busy}
        title={
          fixture
            ? t("Set up a sample preview", "设置示例试听")
            : t("Record your own voice", "录制您自己的声音")
        }
      >
        <div className="grid gap-5">
          <p className="text-body-lg">
            {fixture
              ? t(
                  "Try the enrollment flow with a built-in sample. Your microphone stays off.",
                  "使用内置音频体验设置过程。此模式不会开启麦克风。",
                )
              : t(
                  "Record only your own voice for 10–30 seconds. Kiro sends the sample to Inworld to create this companion’s voice. Finishing or closing setup clears the recording from this device.",
                  "请录制您自己的声音，时长为 10 至 30 秒。Kiro 将样本发送至 Inworld 来创建此助手的声音。完成或关闭设置后，此设备上的录音会被清除。",
                )}
          </p>
          <Switch
            checked={consent}
            disabled={!!busy || rec.state === "recording"}
            onChange={(v) => {
              setConsent(v);
              if (!v) rec.discard();
            }}
            label={
              fixture
                ? t("Use the synthetic sample for this companion", "同意为此助手使用合成示例")
                : t("I consent to cloning my own voice for this companion", "我同意为此助手克隆我自己的声音")
            }
            size="lg"
          />
          {!fixture && (
            <div className="rounded-lg bg-sunken p-4">
              {rec.state === "recording" ? (
                <Button icon={<Square aria-hidden />} onClick={rec.stop} size="lg">
                  {t("Stop recording", "停止录制")} · {rec.seconds}s
                </Button>
              ) : (
                <Button
                  onClick={() => void rec.begin()}
                  loading={rec.state === "starting" || rec.state === "processing"}
                  disabled={!consent || !!busy}
                  icon={<Mic aria-hidden />}
                  size="lg"
                >
                  {rec.sample ? t("Record again", "重新录制") : t("Start recording", "开始录制")}
                </Button>
              )}
              <p className="mt-2 text-sm text-muted" role="status">
                {rec.state === "recording"
                  ? t("Recording stops at 30 seconds.", "录音会在 30 秒后自动停止。")
                  : t("Speak naturally, as you would to your family.", "请像平时和家人交谈一样自然地说话。")}
              </p>
              {localUrl && (
                <audio
                  className="mt-3 w-full"
                  controls
                  src={localUrl}
                  aria-label={t("Your recording", "您的录音")}
                />
              )}
              {rec.error && (
                <p className="mt-2 text-danger" role="alert">
                  {rec.error === "duration"
                    ? t("Record at least 10 seconds, then try again.", "请至少录制 10 秒，然后重试。")
                    : t(
                        "Could not record. Check your browser’s microphone permission.",
                        "无法录音，请检查浏览器的麦克风权限。",
                      )}
                </p>
              )}
            </div>
          )}
          {error && <Notice tone="danger">{error}</Notice>}
          <Button
            variant="primary"
            size="lg"
            disabled={!consent || (!fixture && !rec.sample)}
            loading={busy === "enroll"}
            onClick={() =>
              void run("enroll", async () => {
                const data = fixture
                  ? { use_fixture: true as const }
                  : { audio_wav_base64: await wavBase64(rec.sample!) };
                await familyApi.enroll(agent, zh ? "zh" : "en", data);
                close();
              })
            }
          >
            {fixture ? t("Create sample preview", "生成示例试听") : t("Create voice preview", "生成声音试听")}
          </Button>
        </div>
      </Dialog>
    </div>
  );
}
