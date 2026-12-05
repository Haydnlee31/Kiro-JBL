"use client";
/**
 * Voice connection for a Kiro Companion session over WebSockets (zero LiveKit).
 *
 * Streams patient microphone PCM16 to `/v1/ws/companion-voice/{session_id}` (Gemini Live ASR +
 * safety-screened Gemini 4 Neon brain) and plays streamed Gemini 3.8 Flash TTS 24 kHz PCM16 audio
 * via Web Audio API with live voice levels and 3-band spectrum metering for the Companion orb.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import type { CompanionSession } from "@kiro/contracts";
import { api } from "./api";
import { PcmPlayer, startMicPcmStream, type MicStreamer } from "./pcm";

export type VoiceState = "idle" | "connecting" | "connected" | "reconnecting" | "failed";

export interface CompanionVoice {
  state: VoiceState;
  agentAudio: "waiting" | "delayed" | "ready";
  micReady: boolean;
  playbackBlocked: boolean;
  muted: boolean;
  micError: string | null;
  error: string | null;
  toggleMute: () => void;
  commitTurn: () => void;
  leave: () => void;
  unlock: () => void;
  retry: () => void;
  levels: React.RefObject<{ kiro: number; me: number }>;
  spectrum: React.RefObject<Readonly<{ low: number; mid: number; high: number }>>;
}

export function companionCallStatus(
  voice: Pick<CompanionVoice, "state" | "agentAudio" | "playbackBlocked" | "micReady" | "micError" | "muted">,
  providerStatus: CompanionSession["voice_status"],
  activity: CompanionSession["activity"],
) {
  if (voice.state === "failed" || voice.state === "reconnecting") return voice.state;
  if (voice.state !== "connected") return "connecting";
  if (providerStatus === "degraded" || providerStatus === "unavailable") return "voice-trouble";
  if (voice.agentAudio === "delayed") return "agent-delayed";
  if (voice.agentAudio !== "ready") return "waiting-for-agent";
  if (voice.playbackBlocked) return "sound-blocked";
  if (activity === "speaking" || activity === "thinking") return activity;
  if (voice.micError || voice.muted) return "mic-off";
  return voice.micReady ? "listening" : "waiting-for-mic";
}

function rms(an: AnalyserNode, buf: Float32Array<ArrayBuffer>) {
  an.getFloatTimeDomainData(buf);
  let s = 0;
  for (let i = 0; i < buf.length; i++) s += buf[i] * buf[i];
  return Math.min(1, Math.sqrt(s / buf.length) * 4);
}

function bandLevel(bins: Uint8Array, start: number, end: number) {
  let power = 0;
  for (let i = start; i < end; i++) power += bins[i] * bins[i];
  return Math.sqrt(power / Math.max(1, end - start)) / 255;
}

export function useCompanionVoice(sessionId: string | null, enabled: boolean, measureSpectrum = false): CompanionVoice {
  const [generation, setGeneration] = useState(0);
  const [state, setState] = useState<VoiceState>("idle");
  const [agentAudio, setAgentAudio] = useState<CompanionVoice["agentAudio"]>("waiting");
  const [micReady, setMicReady] = useState(false);
  const [playbackBlocked, setPlaybackBlocked] = useState(false);
  const [muted, setMuted] = useState(false);
  const [micError, setMicError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const wsRef = useRef<WebSocket | null>(null);
  const localStreamRef = useRef<MediaStream | null>(null);
  const micStreamerRef = useRef<MicStreamer | null>(null);
  const playerRef = useRef<PcmPlayer | null>(null);
  const mutedRef = useRef(false);
  const levels = useRef({ kiro: 0, me: 0 });
  const spectrum = useRef({ low: 0, mid: 0, high: 0 });
  const raf = useRef<number | null>(null);

  useEffect(() => {
    if (!enabled || state !== "connected" || agentAudio !== "waiting") return;
    const timeout = window.setTimeout(() => {
      setAgentAudio((current) => (current === "waiting" ? "delayed" : current));
    }, 10_000);
    return () => window.clearTimeout(timeout);
  }, [enabled, state, agentAudio]);

  const teardown = useCallback(async () => {
    if (raf.current != null) {
      cancelAnimationFrame(raf.current);
      raf.current = null;
    }
    micStreamerRef.current?.stop();
    micStreamerRef.current = null;
    if (localStreamRef.current) {
      for (const t of localStreamRef.current.getTracks()) t.stop();
      localStreamRef.current = null;
    }
    playerRef.current?.close();
    playerRef.current = null;
    if (wsRef.current) {
      try {
        wsRef.current.close();
      } catch {
        /* ignore */
      }
      wsRef.current = null;
    }
    levels.current = { kiro: 0, me: 0 };
    spectrum.current = { low: 0, mid: 0, high: 0 };
  }, []);

  useEffect(() => {
    if (!sessionId || !enabled) return;
    let cancelled = false;
    setState("connecting");
    setAgentAudio("waiting");
    setMicReady(false);
    setPlaybackBlocked(false);
    setMuted(false);
    mutedRef.current = false;
    setMicError(null);
    setError(null);

    (async () => {
      try {
        const tok = await api.companionMediaToken(sessionId);
        if (cancelled) return;
        if (tok.room !== "companion-" + sessionId) throw new Error("Voice session changed.");

        const player = new PcmPlayer(measureSpectrum);
        playerRef.current = player;
        setPlaybackBlocked(player.ctx.state === "suspended");

        const wsBase = tok.url.replace(/^http:\/\//, "ws://").replace(/^https:\/\//, "wss://").replace(/\/$/, "");
        const ws = new WebSocket(
          `${wsBase}/v1/ws/companion-voice/${encodeURIComponent(sessionId)}?token=${encodeURIComponent(tok.token)}`,
        );
        ws.binaryType = "arraybuffer";
        wsRef.current = ws;

        ws.onopen = async () => {
          if (cancelled || wsRef.current !== ws) return;
          setState("connected");
          try {
            const stream = await navigator.mediaDevices.getUserMedia({
              audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
              video: false,
            });
            if (cancelled || wsRef.current !== ws) {
              stream.getTracks().forEach((t) => t.stop());
              return;
            }
            localStreamRef.current = stream;
            micStreamerRef.current = startMicPcmStream(
              stream,
              (pcm) => {
                if (ws.readyState === WebSocket.OPEN) ws.send(pcm);
              },
              () => mutedRef.current,
            );
            setMicReady(true);
            setMicError(null);
          } catch (e) {
            if (cancelled) return;
            setMicError(
              e instanceof Error && /denied|NotAllowed|Permission/i.test(e.name + e.message) ? "denied" : "unavailable",
            );
          }

          // Start audio level & spectrum loop for the orb
          const buf = new Float32Array(new ArrayBuffer(512 * 4));
          const bins = new Uint8Array(player.analyser.frequencyBinCount);
          const binAt = (hz: number) => Math.min(bins.length, Math.ceil((hz * player.analyser.fftSize) / player.ctx.sampleRate));
          const lowStart = binAt(80);
          const midStart = binAt(420);
          const highStart = binAt(2000);
          const highEnd = binAt(8000);
          const loop = () => {
            if (cancelled || playerRef.current !== player) return;
            levels.current.kiro = levels.current.kiro * 0.6 + rms(player.analyser, buf) * 0.4;
            const micAn = micStreamerRef.current?.analyser;
            levels.current.me = micAn && !mutedRef.current ? levels.current.me * 0.6 + rms(micAn, buf) * 0.4 : 0;
            if (measureSpectrum) {
              player.analyser.getByteFrequencyData(bins);
              spectrum.current.low = bandLevel(bins, lowStart, midStart);
              spectrum.current.mid = bandLevel(bins, midStart, highStart);
              spectrum.current.high = bandLevel(bins, highStart, highEnd);
            }
            raf.current = requestAnimationFrame(loop);
          };
          raf.current = requestAnimationFrame(loop);
        };

        ws.onmessage = (ev) => {
          if (cancelled) return;
          if (ev.data instanceof ArrayBuffer) {
            player.enqueue(ev.data);
            return;
          }
          try {
            const msg = JSON.parse(String(ev.data));
            if (msg.type === "agent_ready") setAgentAudio("ready");
            else if (msg.type === "speaking_stop") player.flush();
          } catch {
            /* ignore */
          }
        };

        ws.onclose = () => {
          if (!cancelled && wsRef.current === ws) {
            setState("failed");
            void teardown();
          }
        };
      } catch (e) {
        if (cancelled) return;
        setState("failed");
        setError(e instanceof Error ? e.message : "Could not connect voice.");
      }
    })();

    return () => {
      cancelled = true;
      void teardown();
    };
  }, [sessionId, enabled, measureSpectrum, teardown, generation]);

  useEffect(() => {
    if (!enabled && wsRef.current) void teardown().then(() => setState("idle"));
  }, [enabled, teardown]);
  useEffect(() => () => void teardown(), [teardown]);

  const toggleMute = useCallback(() => {
    const next = !muted;
    mutedRef.current = next;
    if (localStreamRef.current) {
      for (const t of localStreamRef.current.getAudioTracks()) t.enabled = !next;
    }
    setMuted(next);
  }, [muted]);

  const unlock = useCallback(() => {
    playerRef.current?.unlock();
    setPlaybackBlocked(false);
  }, []);

  const commitTurn = useCallback(() => {
    playerRef.current?.unlock();
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: "commit_turn" }));
    }
  }, []);

  const leave = useCallback(() => void teardown().then(() => setState("idle")), [teardown]);
  const retry = useCallback(() => setGeneration((v) => v + 1), []);

  return { state, agentAudio, micReady, playbackBlocked, muted, micError, error, toggleMute, commitTurn, leave, unlock, retry, levels, spectrum };
}
