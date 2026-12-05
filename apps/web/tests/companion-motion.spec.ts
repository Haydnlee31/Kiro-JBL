import { expect, test } from "@playwright/test";
import { createOrbMotion, stillOrbFrame } from "../components/patient/orbMotion";

const silence = { level: 0, low: 0, mid: 0, high: 0 };
const vowel = { level: .72, low: .7, mid: .33, high: .05 };

test("a voiced attack crosses the glass once and releases consistently at different refresh rates", () => {
  const releases = [];
  for (const hz of [30, 60, 120]) {
    const motion = createOrbMotion();
    let crests = 0;
    let lastTravel = 1;
    let peak = 0;
    for (let i = 0; i < hz; i++) {
      const voiced = i < hz / 2;
      const frame = motion.step(1 / hz, "speaking", voiced ? vowel : silence);
      if (frame.travel < lastTravel) crests++;
      lastTravel = frame.travel;
      peak = Math.max(peak, frame.onset);
    }
    expect(crests).toBe(1);
    expect(peak).toBeGreaterThan(.3);
    const after = motion.step(1 / hz, "speaking", silence);
    expect(after.onset).toBe(0);
    releases.push(after.low);
  }
  expect(Math.max(...releases) - Math.min(...releases)).toBeLessThan(.012);
});

test("a patient’s voice and a resumed tab never generate a Kiro speech crest", () => {
  const motion = createOrbMotion();
  for (let i = 0; i < 60; i++) {
    const frame = motion.step(1 / 60, "listening", vowel);
    expect(frame.onset).toBe(0);
    expect([frame.low, frame.mid, frame.high]).toEqual([0, 0, 0]);
  }
  const resumed = motion.step(120, "speaking", vowel);
  expect(resumed.time).toBeLessThan(2);
  expect(resumed.onset).toBe(0);
  for (let i = 0; i < 32; i++) motion.step(1 / 60, "speaking", silence);
  expect(motion.step(1 / 60, "speaking", vowel).onset).toBeGreaterThan(0);
  expect(stillOrbFrame("speaking")).toMatchObject({ speaking: 1, level: 0, onset: 0, time: 0 });
});

test("the light sweeps forward through a phrase and slows at its current position during a pause", () => {
  const motion = createOrbMotion();
  let position = 0;
  function advance(signal: typeof silence) {
    for (let i = 0; i < 60; i++) {
      const next = motion.step(1 / 60, "speaking", signal).time;
      expect(next).toBeGreaterThan(position);
      position = next;
    }
    return position;
  }
  const resting = advance(silence);
  const voiced = advance(vowel);
  const tail = advance(silence);
  const quietAgain = advance(silence);
  expect(voiced - resting).toBeGreaterThan(resting * 2);
  expect(quietAgain - tail).toBeCloseTo(resting, 2);
});
