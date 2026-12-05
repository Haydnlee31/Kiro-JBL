// All measurements are normalized. Time and time constants are in seconds.
type State = "idle" | "speaking" | "listening" | "thinking";
type Signal = { level: number; low: number; mid: number; high: number };

/** Normalized canvas coordinates. Positive y points upward. */
export interface OrbContact { x: number; y: number; hover: number; press: number }

export interface OrbFrame extends Signal {
  time: number; // material clock; the crossing travels faster through an audible phrase
  speaking: number;
  listening: number;
  thinking: number;
  onset: number;   // strength of the single crest currently travelling across the glass
  travel: number;  // crest position, left to right
  breath: number;  // slow drift for the quiet silhouette, independent of the audio envelope
}

export function stillOrbFrame(state: State): OrbFrame {
  return {
    time: 0, level: 0, low: 0, mid: 0, high: 0,
    speaking: Number(state === "speaking"),
    listening: Number(state === "listening"),
    thinking: Number(state === "thinking"),
    onset: 0, travel: 1, breath: 0.42,
  };
}

function normalized(value: number) {
  return Number.isFinite(value) ? Math.max(0, Math.min(1, value)) : 0;
}

// Exponential attack/release has the same response at different display refresh rates.
function follow(current: number, target: number, dt: number, attack: number, release: number) {
  return current + (target - current) * -Math.expm1(-dt / (target > current ? attack : release));
}

const crossingTime = 0.44;
const minimumSpacing = 0.50;

export function createOrbMotion() {
  const frame = stillOrbFrame("idle");
  let crestAge = minimumSpacing;
  let crestStrength = 0;
  let background = 0;
  let breathTime = 0;
  let armed = true;

  // Reuse this frame for rendering. Consumers taking snapshots should copy it.
  function step(dt: number, state: State, signal: Signal): OrbFrame {
    if (!Number.isFinite(dt) || dt <= 0) return frame;
    // Material drift pauses with the canvas. The full elapsed interval below
    // still expires a syllable that finished while the tab was hidden.
    const visibleDt = Math.min(dt, 0.25);
    const speaking = state === "speaking";
    const listening = state === "listening";
    const rawLevel = speaking || listening ? normalized(signal.level) : 0;
    const low = speaking ? normalized(signal.low) : 0;
    const mid = speaking ? normalized(signal.mid) : 0;
    const high = speaking ? normalized(signal.high) : 0;
    const spectralEnergy = 0.34 * low + 0.47 * mid + 0.19 * high;
    const energy = 0.45 * rawLevel + 0.55 * spectralEnergy;

    // A suspended tab has no samples for the missing interval. Let its tails expire
    // and prime the detector with the returning sample instead of inventing an onset.
    const gap = dt > 0.25;
    if (gap) {
      background = speaking ? energy : 0;
      crestAge = minimumSpacing;
    }
    const novelty = energy - background;
    if (!speaking || novelty < 0.035) armed = true;
    if (speaking && !gap && armed && spectralEnergy > 0.045 && novelty > 0.08 + background * 0.18) {
      armed = false;
      if (crestAge >= minimumSpacing - 1e-6) {
        crestStrength = normalized(novelty * 1.6);
        crestAge = 0;
      }
    }
    background = follow(background, speaking ? energy : 0, dt, 0.19, 0.11);
    crestAge += dt;
    frame.travel = Math.min(1, crestAge / crossingTime);
    frame.onset = crestStrength * -Math.expm1(-crestAge / 0.026) * (1 - frame.travel) ** 1.45;

    frame.level = follow(frame.level, gap ? 0 : rawLevel, dt, 0.055, 0.17);
    frame.low = follow(frame.low, gap ? 0 : low, dt, 0.085, 0.26);
    frame.mid = follow(frame.mid, gap ? 0 : mid, dt, 0.045, 0.18);
    frame.high = follow(frame.high, gap ? 0 : high, dt, 0.024, 0.105);
    frame.speaking = follow(frame.speaking, Number(speaking), dt, 0.16, 0.26);
    frame.listening = follow(frame.listening, Number(listening), dt, 0.20, 0.22);
    frame.thinking = follow(frame.thinking, Number(state === "thinking"), dt, 0.28, 0.24);
    // Integrate speed so pauses slow the sweep at its current position. Moving
    // its phase directly with volume would jump the light backward on release.
    const voice = frame.speaking * (1.65 * frame.level + .85 * frame.mid + .35 * frame.high);
    frame.time += visibleDt * (.50 + voice);
    breathTime += visibleDt;
    frame.breath = 0.42 + 0.32 * Math.sin(breathTime * Math.PI * 2 / 7.6) * (1 - frame.level);
    return frame;
  }
  return { step };
}
