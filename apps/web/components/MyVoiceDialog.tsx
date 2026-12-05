"use client";
/**
 * Gemini Voice Replication Studio ("My Voice") for Doctors, Nurses, and Patients.
 *
 * Records two clean 24 kHz mono 16-bit WAV clips directly in the browser:
 *   1. Reference sample (10-30s of natural speech)
 *   2. Google's mandatory spoken consent phrase
 * Calls POST /v1/me/voice/replicate -> Gemini `client.voices.create(store=True)` so Kiro can
 * speak this user's live call translations in their own voice across English, Mandarin, and Malay.
 */
import { Check, Mic, Play, Square, Trash2, Volume2 } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { apiBlob, request } from "@/lib/api";
import { blobToBase64, encodeWav24k, startMicPcmStream, type MicStreamer } from "@/lib/pcm";
import { Button, Dialog, Notice, cx } from "./ui";

interface MyVoiceState {
  has_voice: boolean;
  voice_id: string | null;
  live_available: boolean;
}

const CONSENT_PHRASE_EN =
  "I am the owner of this voice and I consent to Google using this voice to create a synthetic voice model.";

const PREVIEW_SAMPLES: Record<string, { label: string; text: string }> = {
  en: { label: "English", text: "Hello, your appointment is confirmed for Thursday afternoon at three o'clock." },
  zh: { label: "中文 (Mandarin)", text: "您好，您的复诊已经安排在星期四下午三点，请记得按时吃药。" },
  ms: { label: "Bahasa Melayu", text: "Hello, temujanji anda telah disahkan pada hari Khamis pukul tiga petang." },
};

function useWavRecorder() {
  const [recording, setRecording] = useState(false);
  const [seconds, setSeconds] = useState(0);
  const [blob, setBlob] = useState<Blob | null>(null);
  const [url, setUrl] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const chunksRef = useRef<Int16Array[]>([]);
  const streamRef = useRef<MediaStream | null>(null);
  const streamerRef = useRef<MicStreamer | null>(null);
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const stop = useCallback(() => {
    if (timerRef.current) clearInterval(timerRef.current);
    timerRef.current = null;
    streamerRef.current?.stop();
    streamerRef.current = null;
    if (streamRef.current) {
      for (const t of streamRef.current.getTracks()) t.stop();
      streamRef.current = null;
    }
    setRecording(false);
    if (chunksRef.current.length > 0) {
      const wav = encodeWav24k(chunksRef.current);
      setBlob(wav);
      setUrl((prev) => {
        if (prev) URL.revokeObjectURL(prev);
        return URL.createObjectURL(wav);
      });
    }
  }, []);

  const start = useCallback(async () => {
    setError(null);
    chunksRef.current = [];
    setBlob(null);
    setSeconds(0);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
        video: false,
      });
      streamRef.current = stream;
      streamerRef.current = startMicPcmStream(
        stream,
        (pcm) => {
          chunksRef.current.push(new Int16Array(pcm.slice(0)));
        },
        () => false,
      );
      setRecording(true);
      const t0 = Date.now();
      timerRef.current = setInterval(() => {
        const s = Math.floor((Date.now() - t0) / 1000);
        setSeconds(s);
        if (s >= 28) stop();
      }, 250);
    } catch {
      setError("Could not access microphone. Please allow microphone permission.");
    }
  }, [stop]);

  useEffect(() => () => stop(), [stop]);

  return { recording, seconds, blob, url, error, start, stop };
}

export function MyVoiceDialog({
  open,
  onClose,
  zh = false,
  onChanged,
}: {
  open: boolean;
  onClose: () => void;
  zh?: boolean;
  onChanged?: (hasVoice: boolean) => void;
}) {
  const t = (en: string, cn: string) => (zh ? cn : en);
  const [state, setState] = useState<MyVoiceState | null>(null);
  const [busy, setBusy] = useState(false);
  const [previewLang, setPreviewLang] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [okMsg, setOkMsg] = useState<string | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);

  const refRec = useWavRecorder();
  const consentRec = useWavRecorder();

  useEffect(() => {
    if (!open) return;
    setError(null);
    setOkMsg(null);
    void request<MyVoiceState>("GET", "/v1/me/voice")
      .then(setState)
      .catch(() => setState({ has_voice: false, voice_id: null, live_available: false }));
  }, [open]);

  async function enroll() {
    if (!refRec.blob || !consentRec.blob) return;
    setBusy(true);
    setError(null);
    setOkMsg(null);
    try {
      const [source_audio_b64, consent_audio_b64] = await Promise.all([
        blobToBase64(refRec.blob),
        blobToBase64(consentRec.blob),
      ]);
      const res = await request<MyVoiceState>("POST", "/v1/me/voice/replicate", {
        source_audio_b64,
        consent_audio_b64,
      });
      setState(res);
      onChanged?.(res.has_voice);
      setOkMsg(t("Your voice is ready! Kiro will now use your voice when translating your live calls.", "您的声音已创建成功！Kiro 在实时通话翻译时将使用您的声音。"));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Voice replication failed.");
    } finally {
      setBusy(false);
    }
  }

  async function preview(lang: string) {
    setPreviewLang(lang);
    setError(null);
    try {
      const sample = PREVIEW_SAMPLES[lang];
      const wav = await apiBlob("/v1/me/voice/preview", { text: sample.text, language: lang });
      const u = URL.createObjectURL(wav);
      if (audioRef.current) {
        audioRef.current.pause();
        audioRef.current.src = u;
        await audioRef.current.play();
      } else {
        const el = new Audio(u);
        audioRef.current = el;
        await el.play();
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not play preview.");
    } finally {
      setPreviewLang(null);
    }
  }

  async function remove() {
    setBusy(true);
    setError(null);
    setOkMsg(null);
    try {
      const res = await request<MyVoiceState>("DELETE", "/v1/me/voice");
      setState(res);
      onChanged?.(res.has_voice);
      setOkMsg(t("Your cloned voice has been deleted.", "已删除您的克隆声音。"));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not remove voice.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={t("My Voice (Gemini Voice Replication)", "我的声音（Gemini 声音克隆）")}
      description={t(
        "Let Kiro speak your translated words in your own voice during live calls (English, Mandarin & Malay).",
        "让 Kiro 在实时通话翻译时用您自己的声音向对方朗读翻译内容。",
      )}
    >
      <div className="flex flex-col gap-4">
        {state && !state.live_available && (
          <Notice tone="warn">
            {t("Live Gemini API key is required to create or preview a replicated voice.", "需要配置 live 模式的 Gemini API 密钥才能使用声音克隆。")}
          </Notice>
        )}

        {state?.has_voice && (
          <div className="rounded-xl border border-line bg-sunken/60 p-3.5">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-sm font-medium text-ink">
                <Check className="size-4 text-success" />
                {t("Voice cloned and active for live call translation", "已启用：实时通话翻译将使用您的声音")}
              </div>
              <Button variant="ghost" size="sm" onClick={() => void remove()} loading={busy} icon={<Trash2 className="size-4" />}>
                {t("Delete", "删除")}
              </Button>
            </div>
            <p className="mt-2 text-caption text-muted">
              {t("Audition your voice speaking another language:", "试听您的声音说不同语言：")}
            </p>
            <div className="mt-2 flex flex-wrap gap-2">
              {Object.entries(PREVIEW_SAMPLES).map(([code, s]) => (
                <Button
                  key={code}
                  variant="secondary"
                  size="sm"
                  loading={previewLang === code}
                  disabled={!!previewLang || !state.live_available}
                  onClick={() => void preview(code)}
                  icon={<Volume2 className="size-3.5" />}
                >
                  {s.label}
                </Button>
              ))}
            </div>
          </div>
        )}

        {/* Step 1: 10-30s Reference audio */}
        <div className="rounded-xl border border-line bg-surface p-3.5">
          <p className="text-sm font-medium text-ink">
            {t("1. Record a 10–25 second sample of your normal voice", "1. 录制 10–25 秒自然说话的语音样本")}
          </p>
          <p className="mt-1 text-caption text-muted">
            {t(
              "Read naturally in a quiet spot: e.g. talk about your day, or say a few clinic sentences clearly.",
              "请在安静环境中自然朗读一两句话，例如介绍今天的天气或日常安排。",
            )}
          </p>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <Button
              variant={refRec.recording ? "danger" : "secondary"}
              size="sm"
              onClick={refRec.recording ? refRec.stop : () => void refRec.start()}
              disabled={consentRec.recording || busy}
              icon={refRec.recording ? <Square className="size-3.5" /> : <Mic className="size-3.5" />}
            >
              {refRec.recording ? t(`Stop (${refRec.seconds}s)`, `停止 (${refRec.seconds}秒)`) : t("Record sample", "开始录音")}
            </Button>
            {refRec.url && !refRec.recording && (
              <audio controls src={refRec.url} className="h-8 max-w-[200px]" />
            )}
          </div>
          {refRec.error && <p className="mt-2 text-caption text-danger">{refRec.error}</p>}
        </div>

        {/* Step 2: Mandatory spoken consent phrase */}
        <div className="rounded-xl border border-line bg-surface p-3.5">
          <p className="text-sm font-medium text-ink">
            {t("2. Record Google's spoken consent phrase", "2. 录制 Google 语音授权声明")}
          </p>
          <blockquote className="mt-1.5 rounded-lg bg-sunken px-3 py-2 text-[13px] leading-relaxed text-ink">
            “{CONSENT_PHRASE_EN}”
          </blockquote>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <Button
              variant={consentRec.recording ? "danger" : "secondary"}
              size="sm"
              onClick={consentRec.recording ? consentRec.stop : () => void consentRec.start()}
              disabled={refRec.recording || busy}
              icon={consentRec.recording ? <Square className="size-3.5" /> : <Mic className="size-3.5" />}
            >
              {consentRec.recording
                ? t(`Stop (${consentRec.seconds}s)`, `停止 (${consentRec.seconds}秒)`)
                : t("Record consent", "录制授权声明")}
            </Button>
            {consentRec.url && !consentRec.recording && (
              <audio controls src={consentRec.url} className="h-8 max-w-[200px]" />
            )}
          </div>
          {consentRec.error && <p className="mt-2 text-caption text-danger">{consentRec.error}</p>}
        </div>

        {error && <Notice tone="danger">{error}</Notice>}
        {okMsg && <Notice tone="success">{okMsg}</Notice>}

        <div className="flex justify-end gap-2 pt-1">
          <Button variant="ghost" onClick={onClose}>
            {t("Close", "关闭")}
          </Button>
          <Button
            variant="primary"
            loading={busy}
            disabled={!refRec.blob || !consentRec.blob || refRec.recording || consentRec.recording || !state?.live_available}
            onClick={() => void enroll()}
            icon={<Play className="size-4" />}
            className={cx(!refRec.blob || !consentRec.blob ? "opacity-60" : "")}
          >
            {state?.has_voice ? t("Replace my voice", "更新我的声音") : t("Clone my voice", "创建我的声音")}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
