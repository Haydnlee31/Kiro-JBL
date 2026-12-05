"use client";
/**
 * Pure Firebase WebRTC P2P + WebSocket Assist media hook for one nurse call (used by BOTH patient and nurse screens).
 *
 * - Human-to-human voice runs over WebRTC P2P, signaled via Cloud Firestore (`rtc_rooms/{room}/signals`) when
 *   Firebase env vars are configured, or via `/v1/ws/rtc/{room}` fallback relay in local dev / tests.
 * - Per-speaker microphone PCM audio streams over `/v1/ws/call-assist/{call_id}` to Gemini Live ASR
 *   (`gemini-3.5-transcribe-live`) ONLY when both people consent to captions.
 * - Private gender-matched interpreter audio (`gemini-3.8-flash-lite-tts`, 24 kHz PCM16) streams back over the
 *   listener's own WebSocket and plays via Web Audio API while ducking the remote human's `<audio>` element.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  addDoc,
  collection,
  onSnapshot,
  query,
  serverTimestamp,
  where,
  type Unsubscribe,
} from "firebase/firestore";
import type { Call } from "@kiro/contracts";
import { api } from "./api";
import { getFirestoreDb, getIceServers, isFirebaseSignalingConfigured } from "./firebase";
import { PcmPlayer, startMicPcmStream, type MicStreamer } from "./pcm";
import { TERMINAL_CALL } from "./store";

export type MediaState = "idle" | "connecting" | "connected" | "reconnecting" | "disconnected" | "failed";

declare global {
  interface Window {
    __kiroCall?: {
      state: string;
      mediaState: MediaState;
      callId: string | null;
      remoteAudioLevel(): number;
      remoteParticipants(): string[];
      interpreter?(): { enabled: boolean; active: boolean; connected: boolean; level: number; originalVolume: number };
    };
  }
}

const VOICE_PREFIX = "kiro-voice:";
export const isHiddenParticipant = (identity: string) =>
  identity.startsWith("kiro-assist:") || identity.startsWith(VOICE_PREFIX) || identity.startsWith("kiro-companion:");
export const interpreterTrackName = (listenerUserId: string) => `${VOICE_PREFIX}${listenerUserId}`;

const VOLUME_KEY = "kiro.interpreter.originalVolume";
export const DEFAULT_ORIGINAL_VOLUME = 0.2;
const SPEAKING_THRESHOLD = 0.04;
const SPEAKING_HANGOVER_MS = 450;

function readStoredVolume(): number {
  try {
    const v = window.localStorage.getItem(VOLUME_KEY);
    if (v == null) return DEFAULT_ORIGINAL_VOLUME;
    const n = Number(v);
    return Number.isFinite(n) ? Math.min(1, Math.max(0, n)) : DEFAULT_ORIGINAL_VOLUME;
  } catch {
    return DEFAULT_ORIGINAL_VOLUME;
  }
}

interface Meter {
  ctx: AudioContext;
  analyser: AnalyserNode;
  buf: Float32Array<ArrayBuffer>;
}

function meterLevel(analyser: AnalyserNode, buf: Float32Array<ArrayBuffer>) {
  analyser.getFloatTimeDomainData(buf);
  let sum = 0;
  for (let i = 0; i < buf.length; i++) sum += buf[i] * buf[i];
  return Math.min(1, Math.sqrt(sum / buf.length) * 4);
}

export interface VoiceLevels {
  other: () => number;
  mine: () => number;
}

export interface Interpreter {
  available: boolean;
  enabled: boolean;
  active: boolean;
  waitingForCaptions: boolean;
  connected: boolean;
  speaking: boolean;
  level: () => number;
  originalVolume: number;
  busy: boolean;
  error: string | null;
  setEnabled: (on: boolean) => Promise<void>;
  setOriginalVolume: (v: number) => void;
}

export interface CallMedia {
  mediaState: MediaState;
  muted: boolean;
  micError: string | null;
  mediaError: string | null;
  remoteNames: string[];
  toggleMute: () => void;
  unlockAudio: () => void;
  commitTurn: () => void;
  leave: () => void;
  interpreter: Interpreter;
  voiceLevels: VoiceLevels;
}

export interface CallMediaOptions {
  meId?: string | null;
  onCall?: (call: Call) => void;
}

const LIVE = new Set(["accepted", "active", "reconnecting"]);

export function useCallMedia(call: Call | null, shouldJoin: boolean, opts: CallMediaOptions = {}): CallMedia {
  const [mediaState, setMediaState] = useState<MediaState>("idle");
  const [muted, setMuted] = useState(false);
  const [micError, setMicError] = useState<string | null>(null);
  const [mediaError, setMediaError] = useState<string | null>(null);
  const [remoteNames, setRemoteNames] = useState<string[]>([]);

  const pcRef = useRef<RTCPeerConnection | null>(null);
  const sigWsRef = useRef<WebSocket | null>(null);
  const assistWsRef = useRef<WebSocket | null>(null);
  const firestoreUnsubRef = useRef<Unsubscribe | null>(null);
  const localStreamRef = useRef<MediaStream | null>(null);
  const micStreamerRef = useRef<MicStreamer | null>(null);
  const kiroPlayerRef = useRef<PcmPlayer | null>(null);
  const remoteAudioElRef = useRef<HTMLAudioElement | null>(null);
  const remoteMeterRef = useRef<Meter | null>(null);
  const remotePeersRef = useRef<Map<string, string>>(new Map());
  const audioHost = useRef<HTMLDivElement | null>(null);
  const activeCallRef = useRef<string | null>(null);

  const callId = call?.id ?? null;
  const callStatus = call?.status ?? "none";
  const meId = opts.meId ?? null;
  const onCallRef = useRef(opts.onCall);
  onCallRef.current = opts.onCall;

  // ---- interpreter state
  const humanVolume = useRef(1);
  const mutedRef = useRef(false);
  const kiroLevel = useRef(0);
  const kiroRaf = useRef<number | null>(null);
  const kiroBuf = useRef<Float32Array<ArrayBuffer>>(new Float32Array(new ArrayBuffer(512 * 4)));
  const micBuf = useRef<Float32Array<ArrayBuffer>>(new Float32Array(new ArrayBuffer(512 * 4)));
  const [kiroConnected, setKiroConnected] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [originalVolume, setOriginalVolumeState] = useState(DEFAULT_ORIGINAL_VOLUME);
  const [wantOverride, setWantOverride] = useState<{ callId: string; on: boolean } | null>(null);
  const [interpBusy, setInterpBusy] = useState(false);
  const [interpError, setInterpError] = useState<string | null>(null);
  const diag = useRef({ enabled: false, active: false });

  useEffect(() => setOriginalVolumeState(readStoredVolume()), []);

  useEffect(() => {
    const host = document.createElement("div");
    host.setAttribute("data-testid", "remote-audio-host");
    host.style.display = "none";
    document.body.appendChild(host);
    audioHost.current = host;
    return () => {
      host.remove();
      audioHost.current = null;
    };
  }, []);

  const stopKiroMeter = useCallback(() => {
    if (kiroRaf.current != null) cancelAnimationFrame(kiroRaf.current);
    kiroRaf.current = null;
    kiroPlayerRef.current?.close();
    kiroPlayerRef.current = null;
    kiroLevel.current = 0;
    setSpeaking(false);
  }, []);

  const startKiroPlayer = useCallback(() => {
    if (kiroPlayerRef.current) return kiroPlayerRef.current;
    const player = new PcmPlayer(false);
    kiroPlayerRef.current = player;
    let lastVoiced = 0;
    let shown = false;
    const loop = () => {
      if (kiroPlayerRef.current !== player) return;
      const lvl = meterLevel(player.analyser, kiroBuf.current);
      kiroLevel.current = kiroLevel.current * 0.5 + lvl * 0.5;
      const now = performance.now();
      if (kiroLevel.current > SPEAKING_THRESHOLD) lastVoiced = now;
      const on = now - lastVoiced < SPEAKING_HANGOVER_MS;
      if (on !== shown) {
        shown = on;
        setSpeaking(on);
      }
      kiroRaf.current = requestAnimationFrame(loop);
    };
    kiroRaf.current = requestAnimationFrame(loop);
    return player;
  }, []);

  // Diagnostics / test hook
  useEffect(() => {
    window.__kiroCall = {
      state: callStatus,
      mediaState,
      callId,
      remoteAudioLevel: () => {
        const m = remoteMeterRef.current;
        return m ? meterLevel(m.analyser, m.buf) : 0;
      },
      remoteParticipants: () => Array.from(remotePeersRef.current.keys()),
      interpreter: () => ({
        enabled: diag.current.enabled,
        active: diag.current.active,
        connected: kiroConnected,
        level: kiroLevel.current,
        originalVolume: humanVolume.current,
      }),
    };
  }, [callStatus, mediaState, callId, kiroConnected]);

  const teardown = useCallback(async () => {
    activeCallRef.current = null;
    firestoreUnsubRef.current?.();
    firestoreUnsubRef.current = null;
    micStreamerRef.current?.stop();
    micStreamerRef.current = null;
    if (localStreamRef.current) {
      for (const t of localStreamRef.current.getTracks()) t.stop();
      localStreamRef.current = null;
    }
    if (remoteMeterRef.current) {
      void remoteMeterRef.current.ctx.close().catch(() => {});
      remoteMeterRef.current = null;
    }
    if (remoteAudioElRef.current) {
      remoteAudioElRef.current.pause();
      remoteAudioElRef.current.srcObject = null;
      remoteAudioElRef.current.remove();
      remoteAudioElRef.current = null;
    }
    if (audioHost.current) audioHost.current.innerHTML = "";
    stopKiroMeter();
    setKiroConnected(false);
    if (assistWsRef.current) {
      try {
        assistWsRef.current.close();
      } catch {
        /* ignore */
      }
      assistWsRef.current = null;
    }
    if (sigWsRef.current) {
      try {
        sigWsRef.current.close();
      } catch {
        /* ignore */
      }
      sigWsRef.current = null;
    }
    if (pcRef.current) {
      try {
        pcRef.current.close();
      } catch {
        /* ignore */
      }
      pcRef.current = null;
    }
    remotePeersRef.current.clear();
    setRemoteNames([]);
  }, [stopKiroMeter]);

  const joinable = !!callId && shouldJoin && !TERMINAL_CALL.has(callStatus);

  useEffect(() => {
    if (!callId || !joinable) return;
    if (activeCallRef.current === callId) return;
    activeCallRef.current = callId;
    let cancelled = false;
    setMediaState("connecting");
    setMediaError(null);

    (async () => {
      try {
        const tok = await api.mediaToken(callId);
        if (cancelled) return;

        // 1. Capture local microphone
        let stream: MediaStream | null = null;
        try {
          stream = await navigator.mediaDevices.getUserMedia({
            audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
            video: false,
          });
          if (cancelled) {
            stream.getTracks().forEach((t) => t.stop());
            return;
          }
          localStreamRef.current = stream;
          setMicError(null);
        } catch (e) {
          setMicError(
            e instanceof Error && /denied|NotAllowed|Permission/i.test(e.name + e.message) ? "denied" : "unavailable",
          );
        }

        // 2. Peer-to-peer WebRTC connection for human-to-human audio
        const pc = new RTCPeerConnection({ iceServers: getIceServers() });
        pcRef.current = pc;
        if (stream) {
          for (const track of stream.getAudioTracks()) pc.addTrack(track, stream);
        }

        pc.ontrack = (ev) => {
          if (cancelled) return;
          const remoteStream = ev.streams[0] || new MediaStream([ev.track]);
          let el = remoteAudioElRef.current;
          if (!el) {
            el = document.createElement("audio");
            el.autoplay = true;
            el.setAttribute("data-participant", "remote-human");
            audioHost.current?.appendChild(el);
            remoteAudioElRef.current = el;
          }
          el.srcObject = remoteStream;
          el.volume = humanVolume.current;
          void el.play().catch(() => {});

          try {
            void remoteMeterRef.current?.ctx.close().catch(() => {});
            const ctx = new AudioContext();
            const analyser = ctx.createAnalyser();
            analyser.fftSize = 1024;
            ctx.createMediaStreamSource(remoteStream).connect(analyser);
            void ctx.resume().catch(() => {});
            remoteMeterRef.current = { ctx, analyser, buf: new Float32Array(new ArrayBuffer(analyser.fftSize * 4)) };
          } catch {
            /* decorative */
          }
        };

        pc.onconnectionstatechange = () => {
          if (cancelled || pcRef.current !== pc) return;
          const st = pc.connectionState;
          if (st === "connected") setMediaState("connected");
          else if (st === "disconnected") setMediaState("reconnecting");
          else if (st === "failed") setMediaState("failed");
        };

        // Helper to send signaling payloads either via Firestore or WebSocket relay
        const useFirestore = isFirebaseSignalingConfigured();
        const db = useFirestore ? getFirestoreDb() : null;
        const wsBase = tok.url.replace(/^http:\/\//, "ws://").replace(/^https:\/\//, "wss://").replace(/\/$/, "");
        const sigWs = new WebSocket(`${wsBase}/v1/ws/rtc/${encodeURIComponent(tok.room)}?token=${encodeURIComponent(tok.token)}`);
        sigWsRef.current = sigWs;

        const sendSignal = async (payload: Record<string, unknown>) => {
          if (db) {
            try {
              await addDoc(collection(db, "rtc_rooms", tok.room, "signals"), {
                ...payload,
                from: tok.identity,
                createdAt: serverTimestamp(),
              });
              return;
            } catch {
              /* fall through to WebSocket relay */
            }
          }
          if (sigWs.readyState === WebSocket.OPEN) {
            sigWs.send(JSON.stringify(payload));
          }
        };

        const handleSignal = async (msg: { type?: string; from?: string; sdp?: RTCSessionDescriptionInit; candidate?: RTCIceCandidateInit }) => {
          if (cancelled || !pcRef.current || msg.from === tok.identity) return;
          try {
            if (msg.type === "offer" && msg.sdp) {
              await pc.setRemoteDescription(new RTCSessionDescription(msg.sdp));
              const answer = await pc.createAnswer();
              await pc.setLocalDescription(answer);
              await sendSignal({ type: "answer", sdp: pc.localDescription?.toJSON() });
            } else if (msg.type === "answer" && msg.sdp) {
              if (pc.signalingState === "have-local-offer") {
                await pc.setRemoteDescription(new RTCSessionDescription(msg.sdp));
              }
            } else if (msg.type === "ice" && msg.candidate) {
              await pc.addIceCandidate(new RTCIceCandidate(msg.candidate));
            }
          } catch {
            /* ignore glare or late ICE */
          }
        };

        pc.onicecandidate = (ev) => {
          if (ev.candidate) void sendSignal({ type: "ice", candidate: ev.candidate.toJSON() });
        };

        if (db) {
          const seen = new Set<string>();
          const q = query(collection(db, "rtc_rooms", tok.room, "signals"), where("from", "!=", tok.identity));
          firestoreUnsubRef.current = onSnapshot(
            q,
            (snap) => {
              snap.docChanges().forEach((chg) => {
                if (chg.type !== "added" || seen.has(chg.doc.id)) return;
                seen.add(chg.doc.id);
                void handleSignal(chg.doc.data() as Record<string, unknown>);
              });
            },
            () => {
              /* Firestore rules or offline: WebSocket signaling relay remains active */
            },
          );
        }

        sigWs.onopen = () => {
          if (!cancelled) setMediaState("connected");
        };
        sigWs.onmessage = (ev) => {
          if (cancelled) return;
          try {
            const msg = JSON.parse(String(ev.data));
            if (msg.type === "peers" && Array.isArray(msg.peers)) {
              for (const p of msg.peers) {
                if (p.identity && !isHiddenParticipant(p.identity)) {
                  remotePeersRef.current.set(p.identity, p.name || p.identity);
                }
              }
              setRemoteNames(Array.from(remotePeersRef.current.values()));
              // Joiner initiates the WebRTC offer when a peer is already in the room
              if (msg.peers.length > 0) {
                void (async () => {
                  const offer = await pc.createOffer();
                  await pc.setLocalDescription(offer);
                  await sendSignal({ type: "offer", sdp: pc.localDescription?.toJSON() });
                })().catch(() => {});
              }
            } else if (msg.type === "peer_joined" && msg.identity) {
              if (!isHiddenParticipant(msg.identity)) {
                remotePeersRef.current.set(msg.identity, msg.name || msg.identity);
                setRemoteNames(Array.from(remotePeersRef.current.values()));
              }
            } else if (msg.type === "peer_left" && msg.identity) {
              remotePeersRef.current.delete(msg.identity);
              setRemoteNames(Array.from(remotePeersRef.current.values()));
            } else {
              void handleSignal(msg);
            }
          } catch {
            /* ignore malformed */
          }
        };
        sigWs.onerror = () => {
          if (!cancelled && pc.connectionState !== "connected") setMediaState("reconnecting");
        };

        // 3. Connect Assist WebSocket (per-speaker Gemini Live ASR + private Gemini 3.8 TTS interpreter)
        const assistWs = new WebSocket(
          `${wsBase}/v1/ws/call-assist/${encodeURIComponent(callId)}?token=${encodeURIComponent(tok.token)}`,
        );
        assistWs.binaryType = "arraybuffer";
        assistWsRef.current = assistWs;

        assistWs.onopen = () => {
          if (cancelled) return;
          setKiroConnected(true);
          if (stream) {
            micStreamerRef.current = startMicPcmStream(
              stream,
              (pcm) => {
                if (assistWs.readyState === WebSocket.OPEN) assistWs.send(pcm);
              },
              () => mutedRef.current,
            );
          }
        };
        assistWs.onmessage = (ev) => {
          if (cancelled) return;
          if (ev.data instanceof ArrayBuffer) {
            startKiroPlayer().enqueue(ev.data);
            return;
          }
          try {
            const msg = JSON.parse(String(ev.data));
            if (msg.type === "interpreter_stop") {
              kiroPlayerRef.current?.flush();
            }
          } catch {
            /* ignore */
          }
        };
        assistWs.onclose = () => {
          if (!cancelled) setKiroConnected(false);
        };
      } catch (e) {
        if (cancelled) return;
        setMediaState("failed");
        setMediaError(e instanceof Error ? e.message : "Could not connect audio.");
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [callId, joinable, startKiroPlayer]);

  useEffect(() => {
    if (!activeCallRef.current) return;
    if (!callId || TERMINAL_CALL.has(callStatus) || !shouldJoin) {
      void teardown().then(() => setMediaState("idle"));
      mutedRef.current = false;
      setMuted(false);
    }
  }, [callId, callStatus, shouldJoin, teardown]);

  useEffect(() => () => void teardown(), [teardown]);

  const toggleMute = useCallback(() => {
    const next = !muted;
    mutedRef.current = next;
    if (localStreamRef.current) {
      for (const track of localStreamRef.current.getAudioTracks()) track.enabled = !next;
    }
    setMuted(next);
  }, [muted]);

  const unlockAudio = useCallback(() => {
    void remoteAudioElRef.current?.play().catch(() => {});
    void remoteMeterRef.current?.ctx.resume().catch(() => {});
    kiroPlayerRef.current?.unlock();
  }, []);

  const commitTurn = useCallback(() => {
    kiroPlayerRef.current?.unlock();
    const ws = assistWsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: "commit_turn" }));
    }
  }, []);

  const leave = useCallback(() => {
    void teardown().then(() => setMediaState("idle"));
  }, [teardown]);

  // ---- interpreter state
  const listeners = call?.interpreter_listeners ?? [];
  const activeFor = call?.interpreter_active_for ?? [];
  const serverEnabled = !!meId && listeners.includes(meId);
  const active = !!meId && activeFor.includes(meId);
  const override = wantOverride && wantOverride.callId === callId ? wantOverride.on : null;
  const enabled = override ?? serverEnabled;
  const bothConsented = !!call?.patient_consent && !!call?.staff_consent;
  const available = !!callId && !!meId && LIVE.has(callStatus) && (bothConsented || enabled);
  diag.current = { enabled, active };

  useEffect(() => {
    if (wantOverride && (wantOverride.callId !== callId || wantOverride.on === serverEnabled) && !interpBusy) {
      setWantOverride(null);
    }
  }, [wantOverride, callId, serverEnabled, interpBusy]);

  const targetVolume = active && enabled ? originalVolume : 1;
  useEffect(() => {
    humanVolume.current = targetVolume;
    if (remoteAudioElRef.current) remoteAudioElRef.current.volume = targetVolume;
  }, [targetVolume]);

  const setEnabled = useCallback(
    async (on: boolean) => {
      if (!callId) return;
      setInterpBusy(true);
      setInterpError(null);
      setWantOverride({ callId, on });
      kiroPlayerRef.current?.unlock();
      try {
        const updated = await api.setInterpreter(callId, on);
        onCallRef.current?.(updated);
      } catch (e) {
        setWantOverride(null);
        setInterpError(e instanceof Error ? e.message : "Could not change Kiro's voice.");
      } finally {
        setInterpBusy(false);
      }
    },
    [callId],
  );

  const setOriginalVolume = useCallback((v: number) => {
    const n = Math.min(1, Math.max(0, Number.isFinite(v) ? v : DEFAULT_ORIGINAL_VOLUME));
    setOriginalVolumeState(n);
    try {
      window.localStorage.setItem(VOLUME_KEY, String(n));
    } catch {
      /* ignore */
    }
  }, []);

  const level = useCallback(() => kiroLevel.current, []);

  const voiceLevels = useMemo<VoiceLevels>(
    () => ({
      other: () => {
        const m = remoteMeterRef.current;
        return m ? meterLevel(m.analyser, m.buf) : 0;
      },
      mine: () => {
        if (mutedRef.current || !micStreamerRef.current) return 0;
        return meterLevel(micStreamerRef.current.analyser, micBuf.current);
      },
    }),
    [],
  );

  const interpreter = useMemo<Interpreter>(
    () => ({
      available,
      enabled,
      active,
      waitingForCaptions: available && enabled && !active && !bothConsented,
      connected: kiroConnected,
      speaking: active && kiroConnected && speaking,
      level,
      originalVolume,
      busy: interpBusy,
      error: interpError,
      setEnabled,
      setOriginalVolume,
    }),
    [available, enabled, active, bothConsented, kiroConnected, speaking, level, originalVolume, interpBusy, interpError, setEnabled, setOriginalVolume],
  );

  return { mediaState, muted, micError, mediaError, remoteNames, toggleMute, unlockAudio, commitTurn, leave, interpreter, voiceLevels };
}
