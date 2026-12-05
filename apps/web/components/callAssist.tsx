"use client";
// Shared helpers for the human call screens (patient and nurse). See lib/callAssist.ts for the rules.
import { type RefObject, useCallback, useEffect, useReducer, useRef } from "react";
import type { Call, TranscriptSegment } from "@kiro/contracts";
import { type CallRole, hasTranslatedLine, initialNudge, nudgeReducer, shouldAutoConsent } from "@/lib/callAssist";

// Remembered across remounts (e.g. the nurse switching conversations) so a failed or refused default is not retried.
const tried = new Set<string>();

/** Turn captions on by default once per call, for this screen's own person only. */
export function useAutoCaptions(call: Call, role: CallRole, captionsAllowed: boolean, setConsent: (on: boolean) => Promise<unknown>) {
  const setRef = useRef(setConsent);
  setRef.current = setConsent;
  useEffect(() => {
    if (!shouldAutoConsent(call, role, captionsAllowed, tried)) return;
    tried.add(`${call.id}:${role}`);
    void Promise.resolve()
      .then(() => setRef.current(true))
      .catch(() => {
        /* the manual switch stays available */
      });
  }, [call, role, captionsAllowed]);
}

/**
 * The gentle "Listen to Kiro" offer. `eligible`: different languages, Listen available and off, captions on.
 * State is per mount: key the component that uses it by call id.
 */
export function useListenNudge({
  segments,
  myId,
  lang,
  eligible,
}: {
  segments: readonly TranscriptSegment[];
  myId: string;
  lang: string;
  eligible: boolean;
}) {
  const [state, dispatch] = useReducer(nudgeReducer, undefined, initialNudge);
  const translated = hasTranslatedLine(segments, myId, lang);
  useEffect(() => {
    if (translated) dispatch({ type: "translated", at: Date.now() });
  }, [translated]);
  useEffect(() => {
    if (!eligible) {
      dispatch({ type: "ineligible" });
      return;
    }
    if (state.dueAt == null || state.shown > 0 || state.quiet) return;
    const wait = Math.max(0, state.dueAt - Date.now());
    const t = setTimeout(() => dispatch({ type: "tick", now: Date.now(), eligible: true }), wait + 20);
    return () => clearTimeout(t);
  }, [eligible, state.dueAt, state.shown, state.quiet]);
  const eligibleRef = useRef(eligible);
  eligibleRef.current = eligible;
  return {
    open: state.open && eligible,
    asked: useCallback(() => dispatch({ type: "asked", eligible: eligibleRef.current }), []),
    accept: useCallback(() => dispatch({ type: "accept" }), []),
    dismiss: useCallback(() => dispatch({ type: "dismiss" }), []),
  };
}

const follow = (c: number, x: number, dt: number, attack: number, release: number) =>
  c + (x - c) * -Math.expm1(-dt / (x > c ? attack : release));

/**
 * Drive CSS custom properties from live voice levels without React renders:
 * `--voice` (other person, smoothed), `--voice-slow` (lagging, for outer rings) and `--mine` (my microphone).
 * Writes 0 under reduced motion.
 */
export function useVoiceGlow(target: RefObject<HTMLElement | null>, other: () => number, mine?: () => number) {
  const read = useRef({ other, mine });
  read.current = { other, mine };
  useEffect(() => {
    const el = target.current;
    if (!el) return;
    const reduced = matchMedia("(prefers-reduced-motion: reduce)");
    let raf = 0;
    let last = performance.now();
    let v = 0;
    let slow = 0;
    let m = 0;
    const loop = (now: number) => {
      raf = requestAnimationFrame(loop);
      const dt = Math.min(0.1, (now - last) / 1000);
      last = now;
      if (document.hidden) return;
      const calm = reduced.matches;
      const o = calm ? 0 : read.current.other();
      const me = calm ? 0 : (read.current.mine?.() ?? 0);
      v = follow(v, o, dt, 0.04, 0.16);
      slow = follow(slow, o, dt, 0.12, 0.42);
      m = follow(m, me, dt, 0.04, 0.16);
      el.style.setProperty("--voice", v.toFixed(3));
      el.style.setProperty("--voice-slow", slow.toFixed(3));
      el.style.setProperty("--mine", m.toFixed(3));
    };
    raf = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(raf);
  }, [target]);
}
