"use client";
import { useCallback, useEffect, useRef, useState } from "react";

/** In-memory recording. Downmix and resample through Web Audio so only bounded PCM16 WAV reaches Kiro. */
async function toWav(blob: Blob) {
  const context = new AudioContext();
  let input: AudioBuffer;
  try {
    input = await context.decodeAudioData(await blob.arrayBuffer());
  } finally {
    await context.close();
  }
  if (input.duration < 10 || input.duration > 31) throw new Error("duration");
  const rate = 16000;
  const render = new OfflineAudioContext(1, Math.min(Math.ceil(input.duration * rate), 30 * rate), rate);
  const source = render.createBufferSource();
  source.buffer = input;
  source.connect(render.destination);
  source.start();
  const data = (await render.startRendering()).getChannelData(0);
  const buffer = new ArrayBuffer(44 + data.length * 2);
  const header = new DataView(buffer);
  const writeTag = (offset: number, tag: string) => {
    for (let i = 0; i < tag.length; i++) header.setUint8(offset + i, tag.charCodeAt(i));
  };
  writeTag(0, "RIFF");
  header.setUint32(4, buffer.byteLength - 8, true);
  writeTag(8, "WAVE");
  writeTag(12, "fmt ");
  header.setUint32(16, 16, true);
  header.setUint16(20, 1, true);
  header.setUint16(22, 1, true);
  header.setUint32(24, rate, true);
  header.setUint32(28, rate * 2, true);
  header.setUint16(32, 2, true);
  header.setUint16(34, 16, true);
  writeTag(36, "data");
  header.setUint32(40, data.length * 2, true);
  for (let i = 0; i < data.length; i++) {
    const value = Math.max(-1, Math.min(1, data[i]));
    header.setInt16(44 + 2 * i, value < 0 ? value * 32768 : value * 32767, true);
  }
  return new Blob([buffer], { type: "audio/wav" });
}
export async function wavBase64(blob: Blob) {
  const bytes = new Uint8Array(await blob.arrayBuffer());
  let encoded = "";
  for (let i = 0; i < bytes.length; i += 8192) encoded += String.fromCharCode(...bytes.subarray(i, i + 8192));
  return btoa(encoded);
}
export function useOwnVoiceRecording() {
  const [state, setState] = useState<"idle" | "starting" | "recording" | "processing" | "ready">("idle");
  const [seconds, setSeconds] = useState(0);
  const [sample, setSample] = useState<Blob | null>(null);
  const [error, setError] = useState("");
  const sequence = useRef(0);
  const recorder = useRef<MediaRecorder | null>(null);
  const interval = useRef<ReturnType<typeof setInterval> | undefined>(undefined);
  const stream = useRef<MediaStream | null>(null);
  const cleanup = useCallback(() => {
    ++sequence.current;
    clearInterval(interval.current);
    const capture = recorder.current;
    if (capture && capture.state !== "inactive") {
      capture.onstop = null;
      capture.stop();
    }
    recorder.current = null;
    stream.current?.getTracks().forEach((value) => value.stop());
    stream.current = null;
  }, []);
  const discard = useCallback(() => {
    cleanup();
    setState("idle");
    setSeconds(0);
    setSample(null);
    setError("");
  }, [cleanup]);
  useEffect(() => cleanup, [cleanup]);
  const stop = () => {
    if (recorder.current?.state === "recording") recorder.current.stop();
  };
  async function begin() {
    discard();
    const id = sequence.current;
    setState("starting");
    try {
      if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined")
        throw new Error("unsupported");
      const microphone = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
      });
      if (id !== sequence.current) {
        microphone.getTracks().forEach((value) => value.stop());
        return;
      }
      stream.current = microphone;
      const capture = new MediaRecorder(microphone);
      recorder.current = capture;
      const chunks: BlobPart[] = [];
      capture.ondataavailable = (e) => {
        if (id === sequence.current && e.data.size) chunks.push(e.data);
      };
      capture.onstop = async () => {
        if (id !== sequence.current) return;
        clearInterval(interval.current);
        microphone.getTracks().forEach((value) => value.stop());
        stream.current = null;
        recorder.current = null;
        setState("processing");
        try {
          const wav = await toWav(new Blob(chunks, { type: capture.mimeType }));
          if (id === sequence.current) {
            setSample(wav);
            setState("ready");
          }
        } catch (e) {
          if (id === sequence.current) {
            setError(e instanceof Error ? e.message : "recording");
            setState("idle");
          }
        }
      };
      const start = performance.now();
      capture.start(250);
      setState("recording");
      interval.current = setInterval(() => {
        const secondsElapsed = (performance.now() - start) / 1000;
        setSeconds(Math.min(30, Math.floor(secondsElapsed)));
        if (secondsElapsed >= 30 && capture.state === "recording") capture.stop();
      }, 100);
    } catch (e) {
      if (id === sequence.current) {
        cleanup();
        setState("idle");
        setError(e instanceof Error ? (e.name === "NotAllowedError" ? "denied" : e.message) : "unavailable");
      }
    }
  }
  return { state, seconds, sample, error, begin, stop, discard };
}
