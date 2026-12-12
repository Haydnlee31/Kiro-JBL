import { expect, test } from "@playwright/test";

import { slotParts } from "../lib/format";

test("slot ranges preserve the day period across noon and the date across midnight", () => {
  const noon = slotParts("2030-06-03T03:45Z", "2030-06-03T04:15Z", "Asia/Singapore");
  expect(noon.time).toMatch(/11:45\s*am.*12:15\s*pm/i);
  const midnight = slotParts("2030-06-03T15:45Z", "2030-06-03T16:15Z", "Asia/Singapore");
  expect(midnight.day).toContain("3 Jun");
  expect(midnight.time).toMatch(/11:45\s*pm.*4 Jun.*12:15\s*am/i);
});

test("slot ranges distinguish repeated times at the daylight saving transition", () => {
  const repeated = slotParts("2026-11-01T05:30Z", "2026-11-01T06:30Z", "America/New_York");
  expect(repeated.time).toMatch(/1:30\s*am GMT-4.*1:30\s*am GMT-5/i);
});
