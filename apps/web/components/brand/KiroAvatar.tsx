"use client";
// KiroAvatar — Kiro's abstract, non-human presence: a soft dawn-coloured form whose colours drift slowly and whose
// outline breathes. No face, no eyes, nothing human. Styles live in app/globals.css (.kiro-avatar / .ka-*).
//
//   <KiroAvatar state="speaking" size={200} level={levelRef} label="Kiro is speaking" />
//   <KiroAvatar size={24} />                       // inline chat avatar (decorative)
//
// level: a number 0..1 (re-renders), a ref whose .current is 0..1, or a getter () => 0..1. Refs/getters are read in
// requestAnimationFrame and smoothed, so a voice meter can drive it without re-rendering React.
// Reduced motion: all drift/morph stops and the level is ignored; state is still visible (colour, halo).
import { type CSSProperties, type RefObject, useEffect, useRef } from "react";

export type KiroAvatarState = "idle" | "listening" | "thinking" | "speaking" | "offline";
export type KiroLevel = number | RefObject<number | null | undefined> | (() => number);

export interface KiroAvatarProps {
  state?: KiroAvatarState;
  /** Diameter in px. 20–32 inline, 40–56 lists/headers, 96–240 hero. */
  size?: number;
  level?: KiroLevel;
  /** Accessible name. Omit for decorative use (e.g. next to the visible word "Kiro"). */
  label?: string;
  className?: string;
  style?: CSSProperties;
  "data-testid"?: string;
}

function readLevel(src: KiroLevel | undefined): number {
  if (src == null) return 0;
  if (typeof src === "number") return src;
  if (typeof src === "function") return src();
  return src.current ?? 0;
}

const clamp01 = (v: number) => (Number.isFinite(v) ? Math.min(1, Math.max(0, v)) : 0);

export function KiroAvatar({ state = "idle", size = 40, level, label, className, style, ...rest }: KiroAvatarProps) {
  const ref = useRef<HTMLSpanElement>(null);
  const src = useRef(level);
  src.current = level;
  const live = level != null && typeof level !== "number";
  const reacts = state === "speaking" || state === "listening";

  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    if (!live || !reacts || window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) {
      node.style.setProperty("--lvl", "0");
      return;
    }
    let cur = 0;
    let raf = 0;
    const tick = () => {
      const target = clamp01(readLevel(src.current));
      // Fast attack, gentle release: feels alive without jitter.
      cur += (target - cur) * (target > cur ? 0.45 : 0.12);
      node.style.setProperty("--lvl", cur.toFixed(3));
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [live, reacts]);

  const tier = size <= 32 ? "xs" : size <= 72 ? "sm" : "lg";
  const staticLevel = typeof level === "number" && reacts ? clamp01(level) : undefined;

  return (
    <span
      ref={ref}
      className={["kiro-avatar", className].filter(Boolean).join(" ")}
      data-state={state}
      data-tier={tier}
      data-autolevel={state === "speaking" && level == null ? "" : undefined}
      role={label ? "img" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
      style={{
        width: size,
        height: size,
        fontSize: size,
        ...(staticLevel != null ? ({ "--lvl": staticLevel } as CSSProperties) : null),
        ...style,
      }}
      {...rest}
    >
      <span className="ka-halo" />
      <span className="ka-body">
        <span className="ka-blob ka-b1" />
        <span className="ka-blob ka-b2" />
        <span className="ka-blob ka-b3" />
        <span className="ka-swirl" />
        <span className="ka-sheen" />
      </span>
    </span>
  );
}

/** "Kiro" byline for anything Kiro wrote or said: small avatar + name (+ optional quiet note, e.g. "Translated"). */
export function KiroByline({
  name = "Kiro",
  note,
  state = "idle",
  size = 18,
  className,
}: {
  name?: string;
  note?: React.ReactNode;
  state?: KiroAvatarState;
  size?: number;
  className?: string;
}) {
  return (
    <span className={["inline-flex items-center gap-1.5 text-caption font-medium text-ink-2", className].filter(Boolean).join(" ")}>
      <KiroAvatar size={size} state={state} />
      <span>{name}</span>
      {note && (
        <>
          <span aria-hidden className="text-faint">
            ·
          </span>
          <span className="font-normal text-muted">{note}</span>
        </>
      )}
    </span>
  );
}

// ---------------------------------------------------------------------------------------------------------------
// Compatibility with the previous Companion orb (components/patient/Companion.tsx `KiroOrb`).
//   <KiroOrb activity levels size label/>  ==  <KiroAvatar state={toAvatarState(activity)} level={…} size label/>
// `levels` was a ref of { kiro, me }: Kiro's level drives "speaking", the patient's (×0.7) drives "listening".

export function toAvatarState(activity: string | null | undefined): KiroAvatarState {
  switch (activity) {
    case "listening":
    case "thinking":
    case "speaking":
    case "offline":
      return activity;
    case "connecting":
      return "thinking";
    case "ended":
    case "error":
    case "disconnected":
      return "offline";
    default:
      return "idle";
  }
}

export function KiroOrb({
  activity,
  levels,
  size = 168,
  label,
}: {
  activity: string;
  levels?: RefObject<{ kiro: number; me: number }>;
  size?: number;
  label?: string;
}) {
  const state = toAvatarState(activity);
  const getter = levels
    ? () => {
        const l = levels.current;
        if (!l) return 0;
        return state === "speaking" ? l.kiro : state === "listening" ? l.me * 0.7 : 0;
      }
    : undefined;
  return <KiroAvatar state={state} size={size} level={getter} label={label ?? "Kiro"} data-testid="kiro-orb" />;
}
