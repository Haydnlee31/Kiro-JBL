"use client";
/**
 * Browser PCM16 (24 kHz mono) microphone capture and playback queue for Gemini Live ASR & Gemini 3.8 TTS.
 */

export const PCM_SAMPLE_RATE = 24000;

function resampleFloat32ToInt16(input: Float32Array, fromRate: number, toRate: number): Int16Array {
  if (fromRate === toRate) {
    const out = new Int16Array(input.length);
    for (let i = 0; i < input.length; i++) {
      const s = Math.max(-1, Math.min(1, input[i]));
      out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
    }
    return out;
  }
  const ratio = fromRate / toRate;
  const outLen = Math.max(1, Math.floor(input.length / ratio));
  const out = new Int16Array(outLen);
  for (let i = 0; i < outLen; i++) {
    const pos = i * ratio;
    const idx = Math.floor(pos);
    const frac = pos - idx;
    const a = input[idx] ?? 0;
    const b = input[Math.min(idx + 1, input.length - 1)] ?? a;
    const s = Math.max(-1, Math.min(1, a + (b - a) * frac));
    out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
  }
  return out;
}

export interface MicStreamer {
  analyser: AnalyserNode;
  stop: () => void;
}

/**
 * Captures a MediaStream microphone track as 24 kHz mono PCM16 chunks and invokes `onChunk` when unmuted.
 */
export function startMicPcmStream(
  stream: MediaStream,
  onChunk: (pcm: ArrayBuffer) => void,
  isMuted: () => boolean,
): MicStreamer {
  const ctx = new AudioContext();
  const src = ctx.createMediaStreamSource(stream);
  const analyser = ctx.createAnalyser();
  analyser.fftSize = 512;
  const proc = ctx.createScriptProcessor(2048, 1, 1);
  const zeroGain = ctx.createGain();
  zeroGain.gain.value = 0;

  proc.onaudioprocess = (ev) => {
    if (isMuted()) return;
    const input = ev.inputBuffer.getChannelData(0);
    const pcm16 = resampleFloat32ToInt16(input, ctx.sampleRate, PCM_SAMPLE_RATE);
    onChunk(pcm16.buffer as ArrayBuffer);
  };

  src.connect(analyser);
  src.connect(proc);
  proc.connect(zeroGain);
  zeroGain.connect(ctx.destination);
  void ctx.resume().catch(() => {});

  return {
    analyser,
    stop: () => {
      try {
        proc.onaudioprocess = null;
        src.disconnect();
        analyser.disconnect();
        proc.disconnect();
        zeroGain.disconnect();
      } catch {
        /* ignore */
      }
      void ctx.close().catch(() => {});
    },
  };
}

/**
 * Plays streamed 24 kHz mono PCM16 chunks sequentially via Web Audio API, with AnalyserNode metering
 * and instant fade/flush on barge-in.
 */
export class PcmPlayer {
  readonly ctx: AudioContext;
  readonly analyser: AnalyserNode;
  private readonly gain: GainNode;
  private nextTime = 0;
  private activeSources = new Set<AudioBufferSourceNode>();
  private closed = false;

  constructor(measureSpectrum = false) {
    this.ctx = new AudioContext({ sampleRate: PCM_SAMPLE_RATE });
    this.gain = this.ctx.createGain();
    this.analyser = this.ctx.createAnalyser();
    this.analyser.fftSize = 512;
    if (measureSpectrum) {
      this.analyser.minDecibels = -76;
      this.analyser.maxDecibels = -12;
      this.analyser.smoothingTimeConstant = 0.42;
    }
    this.gain.connect(this.analyser);
    this.analyser.connect(this.ctx.destination);
  }

  enqueue(pcmBytes: ArrayBuffer): void {
    if (this.closed || pcmBytes.byteLength < 2) return;
    const evenLen = pcmBytes.byteLength - (pcmBytes.byteLength % 2);
    const int16 = new Int16Array(pcmBytes, 0, evenLen / 2);
    if (int16.length === 0) return;

    const audioBuf = this.ctx.createBuffer(1, int16.length, PCM_SAMPLE_RATE);
    const channel = audioBuf.getChannelData(0);
    for (let i = 0; i < int16.length; i++) {
      channel[i] = int16[i] / 32768;
    }

    const src = this.ctx.createBufferSource();
    src.buffer = audioBuf;
    src.connect(this.gain);

    const now = this.ctx.currentTime;
    const startAt = Math.max(now + 0.015, this.nextTime);
    this.nextTime = startAt + audioBuf.duration;
    this.activeSources.add(src);
    src.onended = () => {
      this.activeSources.delete(src);
    };
    void this.ctx.resume().catch(() => {});
    src.start(startAt);
  }

  /** Stop all scheduled audio immediately (barge-in). */
  flush(): void {
    for (const src of this.activeSources) {
      try {
        src.stop();
        src.disconnect();
      } catch {
        /* ignore */
      }
    }
    this.activeSources.clear();
    this.nextTime = this.ctx.currentTime;
  }

  unlock(): void {
    void this.ctx.resume().catch(() => {});
  }

  close(): void {
    this.closed = true;
    this.flush();
    void this.ctx.close().catch(() => {});
  }
}

/**
 * Encode 24 kHz mono 16-bit PCM Int16Array chunks into a standard RIFF WAV Blob (recommended by Gemini Voice Replication).
 */
export function encodeWav24k(chunks: Int16Array[], sampleRate = PCM_SAMPLE_RATE): Blob {
  let totalSamples = 0;
  for (const c of chunks) totalSamples += c.length;
  const dataBytes = totalSamples * 2;
  const buf = new ArrayBuffer(44 + dataBytes);
  const view = new DataView(buf);
  const writeStr = (off: number, s: string) => {
    for (let i = 0; i < s.length; i++) view.setUint8(off + i, s.charCodeAt(i));
  };
  writeStr(0, "RIFF");
  view.setUint32(4, 36 + dataBytes, true);
  writeStr(8, "WAVE");
  writeStr(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true); // PCM
  view.setUint16(22, 1, true); // mono
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeStr(36, "data");
  view.setUint32(40, dataBytes, true);
  let offset = 44;
  for (const c of chunks) {
    for (let i = 0; i < c.length; i++, offset += 2) {
      view.setInt16(offset, c[i], true);
    }
  }
  return new Blob([buf], { type: "audio/wav" });
}

export async function blobToBase64(blob: Blob): Promise<string> {
  const arr = new Uint8Array(await blob.arrayBuffer());
  let bin = "";
  const step = 0x8000;
  for (let i = 0; i < arr.length; i += step) {
    bin += String.fromCharCode(...arr.subarray(i, i + step));
  }
  return btoa(bin);
}
