"use client";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Call } from "@kiro/contracts";
import { api, ApiError } from "./api";
import type { LiveKitCall } from "./livekitCall";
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
  const livekitRef = useRef<LiveKitCall | null>(null);
  const cancelJoinRef = useRef<(() => void) | null>(null);
  const sigWsRef = useRef<WebSocket | null>(null);
  const assistWsRef = useRef<WebSocket | null>(null);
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
  const bothConsented = !!call?.patient_consent && !!call?.staff_consent;
  const sendCaptions = useRef(false);
  sendCaptions.current = bothConsented && LIVE.has(callStatus);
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
    if (process.env.NEXT_PUBLIC_KIRO_E2E !== "1") return;
    const diagnostics = {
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
    window.__kiroCall = diagnostics;
    return () => {
      if (window.__kiroCall === diagnostics) delete window.__kiroCall;
    };
  }, [callStatus, mediaState, callId, kiroConnected]);

  const clearRemoteAudio = useCallback(() => {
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
  }, []);

  const teardown = useCallback(async () => {
    cancelJoinRef.current?.();
    cancelJoinRef.current = null;
    activeCallRef.current = null;
    micStreamerRef.current?.stop();
    micStreamerRef.current = null;
    livekitRef.current?.close();
    livekitRef.current = null;
    if (localStreamRef.current) {
      for (const track of localStreamRef.current.getTracks()) track.stop();
      localStreamRef.current = null;
    }
    clearRemoteAudio();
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
  }, [clearRemoteAudio, stopKiroMeter]);

  const joinable = !!callId && shouldJoin && !TERMINAL_CALL.has(callStatus);

  useEffect(() => {
    if (!callId || !joinable || !call) return;
    if (activeCallRef.current === callId) return;
    activeCallRef.current = callId;
    const tokCallId = callId;
    let cancelled = false;
    let retryAssist: ReturnType<typeof setTimeout> | undefined;
    cancelJoinRef.current = () => {
      cancelled = true;
      clearTimeout(retryAssist);
    };
    setMediaState("connecting");
    setMediaError(null);

    function disconnectAudio() {
      if (cancelled) return;
      void teardown();
      setMediaState("disconnected");
      setMediaError("Audio disconnected. Please rejoin the call.");
    }

    (async () => {
      try {
        const requestedAt = Date.now();
        let tok = await api.mediaToken(callId);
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
          for (const track of stream.getAudioTracks()) track.enabled = !mutedRef.current;
          localStreamRef.current = stream;
          setMicError(null);
        } catch (e) {
          if (cancelled) return;
          setMicError(
            e instanceof Error && /denied|NotAllowed|Permission/i.test(e.name + e.message) ? "denied" : "unavailable",
          );
        }

        if (Date.now() - requestedAt > (tok.expires_in_s - 10) * 1000) {
          const fresh = await api.mediaToken(callId);
          if (cancelled) return;
          if (fresh.provider !== tok.provider || fresh.room !== tok.room) throw new Error("Audio provider changed.");
          tok = fresh;
        }

        const wsBase = tok.url.replace(/^http:\/\//, "ws://").replace(/^https:\/\//, "wss://").replace(/\/$/, "");
        const playRemote = (remoteStream: MediaStream | null) => {
          if (cancelled) return;
          if (!remoteStream) return clearRemoteAudio();
          let el = remoteAudioElRef.current;
          if (!el) {
            el = document.createElement("audio");
            el.autoplay = true;
            (el as HTMLAudioElement & { playsInline?: boolean }).playsInline = true;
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

        if (tok.provider === "livekit") {
          if (!tok.livekit?.url || !tok.livekit.token || !["caller", "callee"].includes(tok.livekit.identity)) {
            throw new Error("Missing LiveKit audio credentials.");
          }
          const { createLiveKitCall } = await import("./livekitCall");
          if (cancelled) return;
          const other = tok.livekit.identity === "caller" ? call.callee : call.caller;
          const session = createLiveKitCall(tok.livekit, stream?.getAudioTracks()[0], {
            audio: playRemote,
            state: (state) => {
              if (!cancelled) setMediaState(state);
            },
            peer: (present) => {
              if (cancelled) return;
              remotePeersRef.current.clear();
              if (present) remotePeersRef.current.set(`user:${other.id}`, other.display_name);
              setRemoteNames(present ? [other.display_name] : []);
            },
            disconnected: disconnectAudio,
          });
          livekitRef.current = session;
          if (mutedRef.current) session.setMuted(true);
          await session.connect();
          if (!cancelled) connectAssist(tok.token);
          return;
        }
        if (tok.provider !== "webrtc" || tok.livekit) throw new Error("Unsupported call audio provider.");

        const pc = new RTCPeerConnection({ iceServers: tok.ice_servers ?? [] });
        pcRef.current = pc;
        if (stream) {
          for (const track of stream.getAudioTracks()) pc.addTrack(track, stream);
        } else {
          pc.addTransceiver("audio", { direction: "recvonly" });
        }
        pc.ontrack = (event) => playRemote(event.streams[0] || new MediaStream([event.track]));

        const updatePcState = () => {
          if (cancelled || pcRef.current !== pc) return;
          const st = pc.connectionState;
          const ice = pc.iceConnectionState;
          if (st === "connected" || ice === "connected" || ice === "completed") {
            setMediaState("connected");
            setMediaError(null);
          } else if (st === "disconnected" || ice === "disconnected") {
            setMediaState("reconnecting");
          } else if (st === "failed" || ice === "failed") {
            setMediaState("failed");
            setMediaError("Direct audio blocked by this Wi-Fi network (client isolation / strict firewall). Try mobile hotspot or another network.");
          }
        };
        pc.onconnectionstatechange = updatePcState;
        pc.oniceconnectionstatechange = () => {
          if (cancelled || pcRef.current !== pc) return;
          if (pc.iceConnectionState === "failed" && typeof pc.restartIce === "function") {
            pc.restartIce();
          }
          updatePcState();
        };

        const sigWs = new WebSocket(`${wsBase}/v1/ws/rtc/${encodeURIComponent(tok.room)}?token=${encodeURIComponent(tok.token)}`);
        sigWsRef.current = sigWs;

        const signalOutbox: string[] = [];
        const sendSignal = (payload: Record<string, unknown>) => {
          const raw = JSON.stringify(payload);
          if (sigWs.readyState === WebSocket.OPEN) {
            sigWs.send(raw);
          } else if (sigWs.readyState === WebSocket.CONNECTING) {
            signalOutbox.push(raw);
          }
        };

        const pendingIce: RTCIceCandidateInit[] = [];
        const flushPendingIce = async () => {
          while (pendingIce.length > 0 && pc.remoteDescription) {
            const cand = pendingIce.shift()!;
            try {
              await pc.addIceCandidate(new RTCIceCandidate(cand));
            } catch {
              /* ignore late or duplicate ICE candidate */
            }
          }
        };

        let signalChain: Promise<void> = Promise.resolve();
        const enqueueSignal = (fn: () => Promise<void>) => {
          signalChain = signalChain.then(fn).catch(() => {});
        };

        const maybeSendOffer = (peerIdentity: string) => {
          // Deterministic offerer: lexicographically greater identity initiates when stable, avoiding glare and simultaneous-join deadlocks.
          if (tok.identity <= peerIdentity) return;
          enqueueSignal(async () => {
            if (cancelled || pcRef.current !== pc || pc.signalingState !== "stable" || pc.remoteDescription) return;
            const offer = await pc.createOffer();
            await pc.setLocalDescription(offer);
            sendSignal({ type: "offer", to: peerIdentity, sdp: pc.localDescription?.toJSON() });
          });
        };

        const handleSignal = async (msg: { type?: string; from?: string; sdp?: RTCSessionDescriptionInit; candidate?: RTCIceCandidateInit }) => {
          if (cancelled || !pcRef.current || msg.from === tok.identity) return;
          try {
            if (msg.type === "offer" && msg.sdp) {
              // Polite-peer glare resolution so simultaneous offers never deadlock.
              const polite = tok.identity < (msg.from || "");
              if (pc.signalingState !== "stable") {
                if (!polite) return;
                await pc.setLocalDescription({ type: "rollback" });
              }
              await pc.setRemoteDescription(new RTCSessionDescription(msg.sdp));
              await flushPendingIce();
              const answer = await pc.createAnswer();
              await pc.setLocalDescription(answer);
              sendSignal({ type: "answer", to: msg.from, sdp: pc.localDescription?.toJSON() });
            } else if (msg.type === "answer" && msg.sdp) {
              if (pc.signalingState === "have-local-offer") {
                await pc.setRemoteDescription(new RTCSessionDescription(msg.sdp));
                await flushPendingIce();
              }
            } else if (msg.type === "ice" && msg.candidate) {
              if (!pc.remoteDescription) {
                pendingIce.push(msg.candidate);
              } else {
                await pc.addIceCandidate(new RTCIceCandidate(msg.candidate));
              }
            }
          } catch {
            /* ignore glare or late ICE */
          }
        };

        pc.onicecandidate = (ev) => {
          if (ev.candidate) sendSignal({ type: "ice", candidate: ev.candidate.toJSON() });
        };

        sigWs.onopen = () => {
          while (signalOutbox.length > 0 && sigWs.readyState === WebSocket.OPEN) {
            sigWs.send(signalOutbox.shift()!);
          }
        };
        sigWs.onmessage = (ev) => {
          if (cancelled) return;
          try {
            const msg = JSON.parse(String(ev.data));
            if (msg.type === "peers" && Array.isArray(msg.peers)) {
              for (const p of msg.peers) {
                if (p.identity && !isHiddenParticipant(p.identity)) {
                  remotePeersRef.current.set(p.identity, p.name || p.identity);
                  maybeSendOffer(p.identity);
                }
              }
              setRemoteNames(Array.from(remotePeersRef.current.values()));
            } else if (msg.type === "peer_joined" && msg.identity) {
              if (!isHiddenParticipant(msg.identity)) {
                remotePeersRef.current.set(msg.identity, msg.name || msg.identity);
                setRemoteNames(Array.from(remotePeersRef.current.values()));
                maybeSendOffer(msg.identity);
              }
            } else if (msg.type === "peer_left" && msg.identity) {
              remotePeersRef.current.delete(msg.identity);
              setRemoteNames(Array.from(remotePeersRef.current.values()));
            } else {
              enqueueSignal(() => handleSignal(msg));
            }
          } catch {
            /* ignore malformed */
          }
        };
        sigWs.onerror = () => {
          if (!cancelled && pc.connectionState !== "connected") setMediaState("reconnecting");
        };
        sigWs.onclose = disconnectAudio;

        connectAssist(tok.token);

        function connectAssist(token: string) {
          const assistWs = new WebSocket(
            `${wsBase}/v1/ws/call-assist/${encodeURIComponent(tokCallId)}?token=${encodeURIComponent(token)}`,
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
                  if (sendCaptions.current && assistWs.readyState === WebSocket.OPEN && assistWs.bufferedAmount < 48000) {
                    assistWs.send(pcm);
                  }
                },
                () => mutedRef.current,
              );
            }
          };
          assistWs.onmessage = (event) => {
            if (cancelled) return;
            if (event.data instanceof ArrayBuffer) {
              if (sendCaptions.current && diag.current.enabled && diag.current.active) {
                startKiroPlayer().enqueue(event.data);
              }
              return;
            }
            try {
              if (JSON.parse(String(event.data)).type === "interpreter_stop") kiroPlayerRef.current?.flush();
            } catch {
              return;
            }
          };
          assistWs.onclose = (event) => {
            if (cancelled) return;
            micStreamerRef.current?.stop();
            micStreamerRef.current = null;
            setKiroConnected(false);
            kiroPlayerRef.current?.flush();
            if (event.code >= 4400 || event.code === 1000) return disconnectAudio();
            retryAssist = setTimeout(reopenAssist, event.code === 1013 ? 15000 : 3000);
          };
        }

        async function reopenAssist() {
          if (cancelled) return;
          try {
            const fresh = await api.mediaToken(tokCallId);
            if (cancelled) return;
            if (fresh.room !== tok.room || fresh.provider !== tok.provider) return disconnectAudio();
            connectAssist(fresh.token);
          } catch (error) {
            if (error instanceof ApiError && [401, 403, 404, 409].includes(error.status)) return disconnectAudio();
            if (!cancelled) retryAssist = setTimeout(reopenAssist, 5000);
          }
        }
      } catch (e) {
        if (cancelled) return;
        const livekit = !!livekitRef.current;
        void teardown();
        setMediaState("failed");
        setMediaError(!livekit && e instanceof Error ? e.message : "Could not connect audio.");
      }
    })();

    return () => {
      if (activeCallRef.current === callId) void teardown();
    };
  }, [callId, joinable, startKiroPlayer, clearRemoteAudio, teardown]);

  useEffect(() => {
    if (!joinable) {
      setMediaState("idle");
      mutedRef.current = false;
      setMuted(false);
    }
  }, [joinable]);

  const toggleMute = useCallback(() => {
    const next = !mutedRef.current;
    mutedRef.current = next;
    livekitRef.current?.setMuted(next);
    if (localStreamRef.current) {
      for (const track of localStreamRef.current.getAudioTracks()) track.enabled = !next;
    }
    setMuted(next);
  }, []);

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
  const available = !!callId && !!meId && LIVE.has(callStatus) && (bothConsented || enabled);
  diag.current = { enabled, active };

  useEffect(() => {
    if (wantOverride && (wantOverride.callId !== callId || wantOverride.on === serverEnabled) && !interpBusy) {
      setWantOverride(null);
    }
  }, [wantOverride, callId, serverEnabled, interpBusy]);

  const hearInterpreter = active && enabled && bothConsented;
  useEffect(() => {
    if (!hearInterpreter) kiroPlayerRef.current?.flush();
  }, [hearInterpreter]);

  const targetVolume = hearInterpreter ? originalVolume : 1;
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
