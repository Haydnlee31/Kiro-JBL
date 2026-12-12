import { expect, test, type Page } from "@playwright/test";
import { ACCOUNTS, nurseReady, openAs, patientReady } from "./helpers";

const provider = process.env.KIRO_CALL_E2E_PROVIDER;
test.skip(!provider, "Run against an isolated, seeded Kiro stack with KIRO_CALL_E2E_PROVIDER set.");
test.use({ trace: "off" });

function observe(page: Page) {
  const observed = { livekit: false, direct: false, pcm: 0 };
  page.on("websocket", (socket) => {
    const pathname = new URL(socket.url()).pathname;
    if (pathname.startsWith("/rtc")) observed.livekit = true;
    if (pathname.startsWith("/v1/ws/rtc/")) observed.direct = true;
    if (pathname.startsWith("/v1/ws/call-assist/")) {
      socket.on("framesent", (frame) => { if (Buffer.isBuffer(frame.payload)) observed.pcm++; });
    }
  });
  return observed;
}

async function connected(page: Page) {
  await expect(page.getByTestId("call-state")).toHaveAttribute("data-state", "connected", { timeout: 45_000 });
  await expect.poll(() => page.evaluate(() => window.__kiroCall?.remoteParticipants().length)).toBe(1);
  await expect.poll(() => page.evaluate(() => window.__kiroCall?.remoteAudioLevel())).toBeGreaterThan(0.001);
}

test("revoking a session during a call clears its audio and retires the peer call", async ({ browser }) => {
  const nurse = await openAs(browser, ACCOUNTS.aisha);
  const patient = await openAs(browser, ACCOUNTS.lin, { width: 390, height: 844 });
  try {
    await nurseReady(nurse.page);
    await patientReady(patient.page);
    await expect(patient.page.getByTestId("nurse-presence")).toHaveAttribute("data-online", "true");
    await patient.page.getByTestId("call-nurse").click();
    await nurse.page.getByTestId("incoming-call").getByTestId("accept-call").click();
    await Promise.all([connected(patient.page), connected(nurse.page)]);
    const session = await (await patient.page.request.get("/api/v1/me")).json();
    const logout = await patient.page.request.post("/api/v1/auth/logout", {
      headers: { "x-kiro-csrf": session.csrf_token },
    });
    expect(logout.ok()).toBeTruthy();
    await patient.page.bringToFront();
    await patient.page.evaluate(() => window.dispatchEvent(new Event("focus")));
    await expect(patient.page).toHaveURL(/\/login$/);
    await expect(patient.page.getByTestId("chat")).toHaveCount(0);
    await expect(patient.page.getByTestId("remote-audio-host")).toHaveCount(0);
    await expect(nurse.page.getByTestId("staff-call-panel")).toHaveCount(0, { timeout: 60_000 });
    await expect(nurse.page.locator('[data-testid="remote-audio-host"] audio')).toHaveCount(0);
    await expect.poll(() => nurse.page.evaluate(() => window.__kiroCall?.remoteParticipants().length)).toBe(0);
  } finally {
    await Promise.all([patient.ctx.close(), nurse.ctx.close()]);
  }
});

test("human call uses only the selected transport, shares consent and mute, and releases audio", async ({ browser }) => {
  expect(["livekit", "webrtc"]).toContain(provider);
  const nurse = await openAs(browser, ACCOUNTS.aisha);
  const patient = await openAs(browser, ACCOUNTS.lin, { width: 390, height: 844 });
  const sentByPatient = observe(patient.page);
  const sentByNurse = observe(nurse.page);
  try {
    await nurseReady(nurse.page);
    await patientReady(patient.page);
    await expect(patient.page.getByTestId("nurse-presence")).toHaveAttribute("data-online", "true");
    await patient.page.getByTestId("call-nurse").click();
    await nurse.page.getByTestId("incoming-call").getByTestId("accept-call").click();
    await Promise.all([connected(patient.page), connected(nurse.page)]);
    await expect(patient.page.getByTestId("caption-consent")).toHaveAttribute("aria-checked", "false");
    await expect(nurse.page.getByTestId("staff-caption-consent")).toHaveAttribute("aria-checked", "false");
    await patient.page.getByTestId("caption-consent").click();
    await expect(nurse.page.getByTestId("caption-state")).toContainText("has turned captions on");
    expect([sentByPatient.pcm, sentByNurse.pcm]).toEqual([0, 0]);
    await nurse.page.getByTestId("staff-caption-consent").click();
    for (const observed of [sentByPatient, sentByNurse]) {
      expect(observed.livekit).toBe(provider === "livekit");
      expect(observed.direct).toBe(provider === "webrtc");
      await expect.poll(() => observed.pcm).toBeGreaterThan(0);
    }

    const mute = patient.page.getByTestId("mute");
    await mute.click();
    await expect(mute).toHaveAttribute("aria-pressed", "true");
    await expect.poll(() => nurse.page.evaluate(() => window.__kiroCall?.remoteAudioLevel())).toBeLessThan(0.001);
    const mutedAt = sentByPatient.pcm;
    const otherAt = sentByNurse.pcm;
    await expect.poll(() => sentByNurse.pcm).toBeGreaterThan(otherAt + 10);
    expect(sentByPatient.pcm).toBe(mutedAt);
    await mute.click();
    await expect.poll(() => sentByPatient.pcm).toBeGreaterThan(mutedAt);
    await connected(nurse.page);

    await patient.page.getByTestId("hear-kiro").click();
    await expect.poll(() => patient.page.evaluate(() => window.__kiroCall?.interpreter?.().active)).toBe(true);
    await expect.poll(() => nurse.page.evaluate(() => window.__kiroCall?.interpreter?.().active)).toBe(false);
    await patient.page.getByTestId("caption-consent-off").click();
    await expect.poll(() => patient.page.evaluate(() => window.__kiroCall?.interpreter?.().active)).toBe(false);
    await expect(nurse.page.getByTestId("done-speaking")).toHaveCount(0);
    const stopped = [sentByPatient.pcm, sentByNurse.pcm];
    await patient.page.waitForTimeout(750);
    expect([sentByPatient.pcm, sentByNurse.pcm]).toEqual(stopped);

    if (provider === "livekit") {
      await nurse.page.goto("about:blank");
      await expect.poll(() => patient.page.evaluate(() => window.__kiroCall?.state)).toBe("reconnecting");
      await nurse.page.goto("/nurse");
      await nurseReady(nurse.page);
      await Promise.all([connected(patient.page), connected(nurse.page)]);
    }
    await patient.page.getByTestId("end-call").click();
    await expect(nurse.page.getByTestId("staff-call-panel")).toHaveCount(0);
    for (const page of [patient.page, nurse.page]) {
      await expect(page.locator('[data-testid="remote-audio-host"] audio')).toHaveCount(0);
      await expect.poll(() => page.evaluate(() => window.__kiroCall?.remoteParticipants().length)).toBe(0);
    }
  } finally {
    const end = patient.page.getByTestId("end-call");
    if (await end.isVisible()) await end.click({ timeout: 2000 }).catch(() => {});
    await Promise.all([patient.ctx.close(), nurse.ctx.close()]);
  }
});
