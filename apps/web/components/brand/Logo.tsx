// Kiro brand marks. Pure inline SVG, no fonts required (the wordmark is drawn, not typeset), safe in server and
// client components.
//
//  - KiroMark:     the "petal": a soft circle with one gently squared corner, like a speech bubble, filled with
//                  Kiro's dawn gradient. The living version of this shape is <KiroAvatar/>.
//  - KiroWordmark: lowercase "kiro" drawn with round strokes; the dot of the i carries the dawn gradient.
//  - KiroLogo:     mark + wordmark lockup.
//
// tone  "color" (default) uses the gradient; "mono" uses currentColor for everything (single-colour contexts).
// theme "light" (default) draws ink letters; "dark" draws near-white letters for dark surfaces.
import { useId } from "react";

export type LogoTone = "color" | "mono";
export type LogoTheme = "light" | "dark";

const INK = "#121211";
const PAPER = "#f5f4f1";

/** The petal outline in a 32×32 box: three round corners plus one softly squared corner (bottom-left). */
export const KIRO_PETAL_PATH = "M1 16A15 15 0 0 1 16 1A15 15 0 0 1 31 16A15 15 0 0 1 16 31H5.5A4.5 4.5 0 0 1 1 26.5Z";

function DawnDefs({ id }: { id: string }) {
  return (
    <defs>
      <linearGradient id={`${id}-g`} x1="2" y1="2" x2="30" y2="30" gradientUnits="userSpaceOnUse">
        <stop offset="0" stopColor="#ffc9a0" />
        <stop offset="0.45" stopColor="#f39bab" />
        <stop offset="0.82" stopColor="#ad9cf2" />
        <stop offset="1" stopColor="#7462d6" />
      </linearGradient>
      <radialGradient id={`${id}-h`} cx="10.5" cy="8.5" r="12" gradientUnits="userSpaceOnUse">
        <stop offset="0" stopColor="#fff7ef" stopOpacity="0.95" />
        <stop offset="1" stopColor="#fff7ef" stopOpacity="0" />
      </radialGradient>
    </defs>
  );
}

export function KiroMark({
  size = 28,
  tone = "color",
  title,
  className,
}: {
  size?: number;
  tone?: LogoTone;
  /** Accessible name. Omit when the mark sits next to visible "Kiro" text (it is then decorative). */
  title?: string;
  className?: string;
}) {
  const id = useId().replace(/:/g, "");
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 32 32"
      className={className}
      role={title ? "img" : undefined}
      aria-label={title}
      aria-hidden={title ? undefined : true}
      focusable="false"
    >
      {tone === "color" ? (
        <>
          <DawnDefs id={id} />
          <path d={KIRO_PETAL_PATH} fill={`url(#${id}-g)`} />
          <path d={KIRO_PETAL_PATH} fill={`url(#${id}-h)`} />
        </>
      ) : (
        <path d={KIRO_PETAL_PATH} fill="currentColor" />
      )}
    </svg>
  );
}

/* Wordmark geometry (viewBox 0 0 50 32): baseline 27, x-height 13, ascender 4, stroke 3.3 with round caps. */
const SW = 3.3;
const LETTERS = [
  "M3.6 5.8V25.2", // k stem
  "M3.6 20.6L12.2 14.8", // k arm
  "M7.4 18.2L12.6 25.2", // k leg
  "M18.6 14.8V25.2", // i stem
  "M24.8 25.2V14.8", // r stem
  "M24.8 20.4C24.8 16.6 27.2 14.8 31 14.8", // r shoulder
].join("");

export function KiroWordmark({
  height = 22,
  tone = "color",
  theme = "light",
  title = "Kiro",
  className,
}: {
  height?: number;
  tone?: LogoTone;
  theme?: LogoTheme;
  /** Accessible name; pass "" when the wordmark is decorative. */
  title?: string;
  className?: string;
}) {
  const id = useId().replace(/:/g, "");
  const ink = tone === "mono" ? "currentColor" : theme === "dark" ? PAPER : INK;
  return (
    <svg
      height={height}
      width={(height * 50) / 32}
      viewBox="0 0 50 32"
      className={className}
      role={title ? "img" : undefined}
      aria-label={title || undefined}
      aria-hidden={title ? undefined : true}
      focusable="false"
    >
      {tone === "color" && <DawnDefs id={id} />}
      <g fill="none" stroke={ink} strokeWidth={SW} strokeLinecap="round" strokeLinejoin="round">
        <path d={LETTERS} />
        <circle cx="42.4" cy="20" r="5.2" />
      </g>
      <circle cx="18.6" cy="7.4" r="2.5" fill={tone === "color" ? `url(#${id}-g)` : ink} />
    </svg>
  );
}

export function KiroLogo({
  size = 28,
  tone = "color",
  theme = "light",
  className,
  title = "Kiro",
}: {
  /** Height of the mark in px; the wordmark scales with it. */
  size?: number;
  tone?: LogoTone;
  theme?: LogoTheme;
  className?: string;
  title?: string;
}) {
  return (
    <span
      role="img"
      aria-label={title}
      className={className}
      style={{ display: "inline-flex", alignItems: "center", gap: Math.round(size * 0.28), lineHeight: 0 }}
    >
      <KiroMark size={size} tone={tone} />
      <KiroWordmark height={Math.round(size * 0.92)} tone={tone} theme={theme} title="" />
    </span>
  );
}
