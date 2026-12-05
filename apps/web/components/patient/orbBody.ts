// Physical motion of Kiro's 3D call orb: the glass body floats, leans, spins and squashes on springs, and the dawn
// liquid inside sloshes against the turn. Pure and allocation-free per step, so it can be unit-tested and stays in
// phase at 30, 60 and 120 Hz. Time is in seconds; angles are in radians.
import type { OrbContact, OrbFrame } from "./orbMotion";

export interface OrbDrag {
  dragging: boolean;
  /** Rotation dragged since the previous step (radians). */
  dx: number;
  dy: number;
}

export interface OrbPose {
  yaw: number;
  pitch: number;
  roll: number;
  /** Float height of the orb above its rest point, in orb radii. */
  lift: number;
  /** Vertical squash, volume preserving (1 = round). */
  squash: number;
  scale: number;
  /** Fingertip dent depth, 0..1. */
  press: number;
  /** Tilt of the liquid surface against the turn. */
  sloshX: number;
  sloshZ: number;
  /** Entrance: 0 while the orb drops in, 1 once its light has filled. */
  arrive: number;
  /** Clock for the liquid; runs faster while someone is talking. */
  liquid: number;
  /** Microphone level while Kiro is listening. */
  mic: number;
  /** True while a spring is still visibly moving (draw at full frame rate). */
  active: boolean;
}

interface Spring { x: number; v: number; t: number; f: number; z: number }

const spring = (f: number, z: number, x = 0): Spring => ({ x, v: 0, t: x, f, z });
const tau = Math.PI * 2;

// Fixed 240 Hz substeps keep every refresh rate on the same trajectory.
function stepSpring(s: Spring, dt: number) {
  const w = tau * s.f;
  const n = Math.max(1, Math.ceil(dt * 240 - 1e-9));
  const h = dt / n;
  for (let i = 0; i < n; i++) {
    s.v += (-w * w * (s.x - s.t) - 2 * s.z * w * s.v) * h;
    s.x += s.v * h;
  }
  return s.x;
}

const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));
const finite = (v: number) => (Number.isFinite(v) ? v : 0);

export function stillOrbPose(): OrbPose {
  return {
    yaw: 0, pitch: 0, roll: 0, lift: 0, squash: 1, scale: 1, press: 0,
    sloshX: 0, sloshZ: 0, arrive: 1, liquid: 0, mic: 0, active: false,
  };
}

export function createOrbBody(options: { entrance?: boolean } = {}) {
  const pose = stillOrbPose();
  const entrance = options.entrance ?? true;
  const yaw = spring(1.1, 0.72, entrance ? -1.1 : 0);
  const pitch = spring(1.1, 0.72);
  const lift = spring(1.5, 0.5, entrance ? 1.7 : 0);
  const squash = spring(4.3, 0.26, 1);
  const scale = spring(2.2, 0.45, entrance ? 0.72 : 1);
  const press = spring(6, 0.38);
  const sloshX = spring(1.05, 0.16);
  const sloshZ = spring(1.05, 0.16);
  let clock = 0;
  let arriveClock = entrance ? 0 : 10;
  let spinYaw = 0;
  let spinPitch = 0;
  let spinVelocity = 0;
  let wasDragging = false;

  function step(dt: number, frame: OrbFrame, contact: OrbContact, drag: OrbDrag): OrbPose {
    if (!Number.isFinite(dt) || dt <= 0) return pose;
    // A suspended tab has no frames to integrate. Hold position, drop momentum, keep the entrance finished.
    if (dt > 0.25) {
      for (const s of [yaw, pitch, lift, squash, scale, press, sloshX, sloshZ]) s.v = 0;
      spinVelocity = 0;
      arriveClock += dt;
      dt = 1 / 60;
    }
    clock += dt;
    arriveClock += dt;
    const listening = frame.listening;
    const speaking = frame.speaking;
    const thinking = frame.thinking;

    // Drag to spin: follow the hand, coast on release, then turn back to face the person.
    if (drag.dragging) {
      spinYaw += finite(drag.dx);
      spinPitch = clamp(spinPitch + finite(drag.dy), -0.6, 0.6);
      spinVelocity = clamp(spinVelocity * 0.5 + (finite(drag.dx) / dt) * 0.5, -14, 14);
    } else {
      spinYaw += spinVelocity * dt;
      spinVelocity *= Math.exp(-dt * 1.7);
      spinPitch *= Math.exp(-dt * 2.2);
      if (Math.abs(spinVelocity) < 0.7) {
        const home = Math.round(spinYaw / tau) * tau;
        spinYaw += (home - spinYaw) * -Math.expm1(-dt * 2.4);
      }
    }
    if (wasDragging && !drag.dragging) yaw.v = spinVelocity;
    wasDragging = drag.dragging;

    const hand = drag.dragging ? 0 : contact.hover;
    yaw.t = 0.16 * Math.sin(clock * 0.23) + contact.x * hand * 0.35 + spinYaw;
    pitch.t = 0.05 * Math.sin(clock * 0.19) + 0.15 * listening - contact.y * hand * 0.22 + spinPitch - 0.08 * thinking;
    if (drag.dragging) {
      yaw.x = yaw.t;
      yaw.v = spinVelocity;
    }
    stepSpring(yaw, dt);
    stepSpring(pitch, dt);

    const mic = listening * frame.level;
    lift.t = 0.05 * Math.sin(clock * 1.21) + 0.06 * listening + 0.03 * speaking * frame.low - 0.02 * thinking;
    stepSpring(lift, dt);
    // Each syllable's crest kicks an underdamped spring, so the glass gives a little and wobbles back.
    squash.t = 1 - 0.075 * frame.onset * speaking - 0.02 * speaking * frame.low;
    stepSpring(squash, dt);
    scale.t = 1 + 0.035 * listening * (1 + mic) - 0.02 * thinking;
    stepSpring(scale, dt);
    press.t = drag.dragging ? 0 : contact.press;
    stepSpring(press, dt);
    sloshX.t = clamp(-yaw.v * 0.05, -0.3, 0.3);
    sloshZ.t = clamp(pitch.v * 0.08 + lift.v * 0.05, -0.3, 0.3);
    stepSpring(sloshX, dt);
    stepSpring(sloshZ, dt);

    const fill = clamp((arriveClock - 0.35) / 1.5, 0, 1);
    pose.yaw = yaw.x;
    pose.pitch = pitch.x;
    pose.roll = 0.035 * Math.sin(clock * 0.31) - yaw.v * 0.02;
    pose.lift = lift.x;
    pose.squash = clamp(squash.x, 0.86, 1.12);
    pose.scale = scale.x;
    pose.press = clamp(press.x, 0, 1);
    pose.sloshX = sloshX.x;
    pose.sloshZ = sloshZ.x;
    pose.arrive = 1 - (1 - fill) ** 3;
    pose.liquid += dt * (0.6 + speaking * 1.5 * frame.level + listening * 0.7 * mic + thinking * 0.8);
    pose.mic = mic;
    pose.active = drag.dragging || fill < 1
      || Math.abs(yaw.v) + Math.abs(pitch.v) + Math.abs(squash.v) + Math.abs(press.v) + Math.abs(sloshX.v) + Math.abs(lift.v) * 0.2 > 0.05;
    return pose;
  }

  function replay() {
    arriveClock = 0;
    lift.x = 1.7; lift.v = 0;
    scale.x = 0.72; scale.v = 0;
    yaw.x -= 1.1;
  }

  return { step, replay };
}
