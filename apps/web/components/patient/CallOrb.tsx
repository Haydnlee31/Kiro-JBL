"use client";

import { type RefObject, useEffect, useRef } from "react";
import { createOrb3d } from "./orb3d";
import { createOrbBody, stillOrbPose } from "./orbBody";
import { trackOrbContact } from "./orbContact";
import { createOrbFallback } from "./orbFallback";
import { createOrbGlass } from "./orbGlass";
import { createOrbMotion, stillOrbFrame } from "./orbMotion";
import { trackOrbSpin } from "./orbSpin";
import styles from "./CallOrb.module.css";

type OrbState = Parameters<typeof stillOrbFrame>[0];
export type OrbSignal = { level: number; low: number; mid: number; high: number; microphone: number };

type Props = {
  state: OrbState;
  readSignal: () => OrbSignal;
  reflectedLight: RefObject<HTMLDivElement | null>;
  compact: boolean;
  label: string;
  /** Palm-sized Kiro sitting beside a human call. */
  mini?: boolean;
  testId?: string;
};

type Renderer = { kind: "depth" | "glass"; draw: NonNullable<ReturnType<typeof createOrb3d>>["draw"]; dispose(): void };

// Prefer the 3D glass object; fall back to the flat glass shader, then to the 2D silk canvas.
function createRenderer(canvas: HTMLCanvasElement): Renderer | null {
  const depth = createOrb3d(canvas);
  if (depth) return { kind: "depth", draw: depth.draw, dispose: depth.dispose };
  const glass = createOrbGlass(canvas);
  if (glass) return { kind: "glass", draw: (frame, _pose, touch) => glass.draw(frame, touch), dispose: glass.dispose };
  return null;
}

// WebKit counts recently detached contexts until it collects their canvases.
// Keep one cleared, 1px canvas for a quick return from typing. Buffers,
// programs, sound and per-call motion are disposed on every unmount.
let parkedCanvas: { canvas: HTMLCanvasElement; timeout: number } | null = null;

function takeCanvas() {
  if (parkedCanvas) {
    const { canvas, timeout } = parkedCanvas;
    parkedCanvas = null;
    window.clearTimeout(timeout);
    const gl = canvas.getContext("webgl");
    if (gl && !gl.isContextLost()) return canvas;
  }
  return document.createElement("canvas");
}

function parkCanvas(canvas: HTMLCanvasElement) {
  const gl = canvas.getContext("webgl");
  if (!gl || gl.isContextLost()) return;
  canvas.width = canvas.height = 1;
  const release = () => gl.getExtension("WEBGL_lose_context")?.loseContext();
  if (parkedCanvas) {
    release();
    return;
  }
  const timeout = window.setTimeout(() => { parkedCanvas = null; release(); }, 5000);
  parkedCanvas = { canvas, timeout };
}

export function CallOrb({ readSignal, state, compact, label, reflectedLight, mini, testId = "kiro-orb" }: Props) {
  const rootRef = useRef<HTMLDivElement>(null);
  const materialRef = useRef<HTMLSpanElement>(null);
  const silkRef = useRef<HTMLCanvasElement>(null);
  const castRef = useRef<HTMLSpanElement>(null);
  const echoRef = useRef<HTMLSpanElement>(null);
  const signalRef = useRef(readSignal);
  const stateRef = useRef(state);
  const repaintRef = useRef<(() => void) | null>(null);

  useEffect(() => { signalRef.current = readSignal; }, [readSignal]);
  useEffect(() => {
    stateRef.current = state;
    repaintRef.current?.();
  }, [state]);

  useEffect(() => {
    const root = rootRef.current;
    const material = materialRef.current;
    const silk = silkRef.current;
    const cast = castRef.current;
    const echo = echoRef.current;
    if (!root || !material || !silk || !cast || !echo) return;
    const canvas = takeCanvas();
    material.appendChild(canvas);

    const reduced = matchMedia("(prefers-reduced-motion: reduce)");
    const motion = createOrbMotion();
    const body = createOrbBody({ entrance: !reduced.matches && !mini });
    const contact = trackOrbContact(root, reduced);
    const spin = trackOrbSpin(root, reduced);
    const reflection = reflectedLight.current;
    let glass = createRenderer(canvas);
    let drawSilk = glass ? null : createOrbFallback(silk);
    root.dataset.renderer = glass ? glass.kind : "silk";

    let onscreen = true;
    let animation = 0;
    let lastPaint = 0;
    let audibleUntil = 0;
    let repaint = true;
    let quality = 1;
    let slowSeconds = 0;
    let settling = !reduced.matches;

    const resizeBuffers = () => {
      // Give the oval its actual display aspect at every resolution. The 3D canvas overhangs the orb box
      // (for the halo and the table), so measure the layer it is drawn into.
      const width = (glass ? material : root).clientWidth;
      const height = (glass ? material : root).clientHeight;
      const budget = glass?.kind === "depth" ? 760 : 640;
      const scale = Math.min(2, devicePixelRatio, budget / Math.max(1, width, height)) * quality;
      const pixelsWide = Math.max(1, Math.round(width * scale));
      const pixelsHigh = Math.max(1, Math.round(height * scale));
      for (const target of glass ? [canvas] : [canvas, silk]) {
        if (target.width !== pixelsWide) target.width = pixelsWide;
        if (target.height !== pixelsHigh) target.height = pixelsHigh;
      }
    };

    const draw = (now: number) => {
      animation = 0;
      if (!onscreen || document.hidden) return;
      // Keep the display in phase with syllables. The quiet material gets a slower cadence.
      const interval = stateRef.current === "speaking" || now < audibleUntil || contact.moving || settling || spin.dragging
        ? 1000 / 60 : 1000 / 30;
      const elapsed = lastPaint ? now - lastPaint : interval;
      if (repaint || elapsed >= interval - 1 || reduced.matches) {
        repaint = false;
        const dt = elapsed / 1000;
        lastPaint = now;
        const touch = contact.step(dt);
        let frame;
        let pose;
        if (reduced.matches) {
          frame = stillOrbFrame(stateRef.current);
          pose = stillOrbPose();
        } else {
          const signal = signalRef.current();
          // Playback and session activity arrive on different transports. Keep the
          // first consonant and the audible tail even if a status update arrives late.
          const audible = signal.level > .025 && Math.max(signal.low, signal.mid, signal.high) > .055;
          let gesture = stateRef.current;
          if (audible) {
            gesture = "speaking";
            audibleUntil = now + 440;
          } else if (gesture === "idle" && signal.microphone > .02) gesture = "listening";
          frame = motion.step(dt, gesture, {
            level: gesture === "listening" ? signal.microphone : signal.level,
            low: signal.low, mid: signal.mid, high: signal.high,
          });
          // The body integrates the whole interval: springs keep the same path at any frame rate.
          pose = body.step(dt, frame, touch, spin.take());
          settling = pose.active;
        }
        if (glass) glass.draw(frame, pose, touch);
        else drawSilk?.(frame, touch);
        // The light below the glass lingers after the crest passes. No React updates per frame.
        cast.style.opacity = (.16 + frame.breath * .08 + frame.low * .28 + frame.onset * .22 + touch.press * .15).toFixed(3);
        cast.style.transform = `translateX(calc(-50% + ${(-touch.x * touch.hover * 4).toFixed(2)}px)) scaleX(${(.84 + frame.low * .24 + frame.onset * .18 + touch.press * .08).toFixed(3)})`;

        // A syllable briefly focuses a second caustic on the plane underneath.
        echo.style.opacity = Math.min(.62, frame.onset * 1.45).toFixed(3);
        echo.style.transform = `translateX(-50%) scale(${(.62 + .58 * frame.travel).toFixed(3)}, ${(.63 + .48 * frame.travel).toFixed(3)})`;

        if (reflection) {
          const intensity = frame.speaking * Math.min(1, frame.low * .32 + frame.mid * .42 + frame.onset * .26);
          reflection.style.opacity = intensity.toFixed(3);
        }

        if (glass && !reduced.matches && quality > .55) {
          slowSeconds = elapsed > interval * 1.9 + 8 ? slowSeconds + Math.min(dt, .1) : Math.max(0, slowSeconds - dt / 2);
          if (slowSeconds > .85) {
            quality = Math.max(.55, quality * .77);
            slowSeconds = 0;
            resizeBuffers();
          }
        }
      }
      if (!reduced.matches) animation = requestAnimationFrame(draw);
    };

    const resume = () => {
      cancelAnimationFrame(animation);
      repaint = true;
      if (onscreen && !document.hidden) animation = requestAnimationFrame(draw);
    };
    const contextLost = (event: Event) => {
      event.preventDefault();
      glass?.dispose();
      glass = null;
      drawSilk ??= createOrbFallback(silk);
      root.dataset.renderer = "silk";
      resizeBuffers();
      resume();
    };
    const contextRestored = () => {
      glass = createRenderer(canvas);
      root.dataset.renderer = glass ? glass.kind : "silk";
      resizeBuffers();
      resume();
    };
    const sizeObserver = new ResizeObserver(() => {
      resizeBuffers();
      resume();
    });
    const visibility = new IntersectionObserver(([entry]) => {
      onscreen = entry.isIntersecting;
      resume();
    });

    canvas.addEventListener("webglcontextlost", contextLost);
    canvas.addEventListener("webglcontextrestored", contextRestored);
    reduced.addEventListener("change", resume);
    document.addEventListener("visibilitychange", resume);
    sizeObserver.observe(root);
    visibility.observe(root);
    repaintRef.current = resume;
    resizeBuffers();
    resume();

    return () => {
      repaintRef.current = null;
      cancelAnimationFrame(animation);
      contact.dispose();
      spin.dispose();
      sizeObserver.disconnect();
      visibility.disconnect();
      reduced.removeEventListener("change", resume);
      document.removeEventListener("visibilitychange", resume);
      canvas.removeEventListener("webglcontextlost", contextLost);
      canvas.removeEventListener("webglcontextrestored", contextRestored);
      glass?.dispose();
      canvas.remove();
      if (glass) parkCanvas(canvas);
      if (reflection) reflection.style.opacity = "0";
    };
  }, [reflectedLight, mini]);

  return (
    <div ref={rootRef} role="img" aria-label={label} data-testid={testId} data-state={state}
      className={styles.orb} data-compact={compact || undefined} data-mini={mini || undefined}>
      <span ref={castRef} className={styles.cast} aria-hidden="true" />
      <span ref={echoRef} className={styles.echo} aria-hidden="true" />
      <span className={styles.glass} aria-hidden="true" />
      <canvas ref={silkRef} className={styles.silk} aria-hidden="true" />
      <span ref={materialRef} className={styles.material} aria-hidden="true" />
    </div>
  );
}
