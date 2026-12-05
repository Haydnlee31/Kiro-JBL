import { expect, test } from "@playwright/test";
import { createOrbBody, stillOrbPose } from "../components/patient/orbBody";
import { createOrbMotion, stillOrbFrame } from "../components/patient/orbMotion";

const away = { x: 0, y: 0, hover: 0, press: 0 };
const still = { dragging: false, dx: 0, dy: 0 };
const silence = { level: 0, low: 0, mid: 0, high: 0 };
const vowel = { level: .72, low: .7, mid: .33, high: .05 };

function run(seconds: number, hz: number, state: Parameters<ReturnType<typeof createOrbMotion>["step"]>[1] = "idle") {
  const body = createOrbBody();
  const motion = createOrbMotion();
  let pose = stillOrbPose();
  for (let i = 0; i < Math.round(seconds * hz); i++) pose = body.step(1 / hz, motion.step(1 / hz, state, silence), away, still);
  return { ...pose };
}

test("Kiro drops in, fills with light and comes to rest on the same path at 30, 60 and 120 Hz", () => {
  for (const hz of [30, 60, 120]) {
    const falling = run(0.1, hz);
    expect(falling.lift).toBeGreaterThan(0.8);
    expect(falling.arrive).toBe(0);
    // It lands with a little bounce below its rest height while the light is still filling.
    const bounce = run(0.5, hz);
    expect(bounce.lift).toBeLessThan(0);
    expect(bounce.arrive).toBeLessThan(0.5);
  }
  const settled = [30, 60, 120].map((hz) => run(4, hz));
  for (const pose of settled) {
    expect(pose.arrive).toBe(1);
    expect(Math.abs(pose.lift)).toBeLessThan(0.1);
    expect(pose.scale).toBeCloseTo(1, 2);
  }
  for (const key of ["yaw", "pitch", "lift", "scale"] as const) {
    const values = settled.map((p) => p[key]);
    expect(Math.max(...values) - Math.min(...values)).toBeLessThan(0.01);
  }
});

test("a flick spins Kiro, the liquid sloshes against the turn, and Kiro turns back to face the person", () => {
  const body = createOrbBody({ entrance: false });
  const frame = stillOrbFrame("idle");
  for (let i = 0; i < 6; i++) body.step(1 / 60, frame, away, { dragging: true, dx: 0.12, dy: 0 });
  let pose = body.step(1 / 60, frame, away, still);
  let maxSlosh = 0;
  let maxYaw = 0;
  for (let i = 0; i < 60 * 8; i++) {
    pose = body.step(1 / 60, frame, away, still);
    maxSlosh = Math.max(maxSlosh, Math.abs(pose.sloshX));
    maxYaw = Math.max(maxYaw, pose.yaw);
  }
  expect(maxYaw).toBeGreaterThan(2);
  expect(maxSlosh).toBeGreaterThan(0.05);
  // Home is a whole turn: the front of the glass faces the person again, and the liquid has settled.
  const home = Math.round(pose.yaw / (2 * Math.PI)) * 2 * Math.PI;
  expect(home).not.toBe(0);
  expect(Math.abs(pose.yaw - home)).toBeLessThan(0.25);
  expect(Math.abs(pose.sloshX)).toBeLessThan(0.03);
});

test("listening leans Kiro toward the person; the patient's voice never squashes the glass", () => {
  const body = createOrbBody({ entrance: false });
  const motion = createOrbMotion();
  let pose = stillOrbPose();
  let minSquash = 1;
  for (let i = 0; i < 120; i++) {
    pose = body.step(1 / 60, motion.step(1 / 60, "listening", vowel), away, still);
    minSquash = Math.min(minSquash, pose.squash);
  }
  expect(pose.pitch).toBeGreaterThan(0.08);
  expect(pose.mic).toBeGreaterThan(0.3);
  expect(minSquash).toBeGreaterThan(0.995);
});

test("each syllable Kiro speaks gives the glass a squash that springs back", () => {
  const body = createOrbBody({ entrance: false });
  const motion = createOrbMotion();
  let minSquash = 1;
  for (let i = 0; i < 30; i++) minSquash = Math.min(minSquash, body.step(1 / 60, motion.step(1 / 60, "speaking", vowel), away, still).squash);
  expect(minSquash).toBeLessThan(0.99);
  let pose = stillOrbPose();
  for (let i = 0; i < 120; i++) pose = body.step(1 / 60, motion.step(1 / 60, "speaking", silence), away, still);
  expect(pose.squash).toBeCloseTo(1, 2);
});

test("a press dents the glass, a drag does not, and a resumed tab never throws the orb", () => {
  const body = createOrbBody({ entrance: false });
  const frame = stillOrbFrame("idle");
  let pose = stillOrbPose();
  for (let i = 0; i < 30; i++) pose = body.step(1 / 60, frame, { x: .2, y: .1, hover: 1, press: 1 }, still);
  expect(pose.press).toBeGreaterThan(0.8);
  for (let i = 0; i < 30; i++) pose = body.step(1 / 60, frame, { x: .2, y: .1, hover: 1, press: 1 }, { dragging: true, dx: .01, dy: 0 });
  expect(pose.press).toBeLessThan(0.1);
  const resumed = body.step(120, frame, away, still);
  for (const value of Object.values(resumed)) if (typeof value === "number") expect(Number.isFinite(value)).toBe(true);
  expect(Math.abs(resumed.yaw)).toBeLessThan(1);
  expect(resumed.arrive).toBe(1);
});
