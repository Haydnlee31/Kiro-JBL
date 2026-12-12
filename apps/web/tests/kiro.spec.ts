import { expect, test, type Page } from "@playwright/test";
import { ACCOUNTS, login, nurseReady, openAs, patientReady } from "./helpers";

const SHOTS = "screenshots";

async function sendQuestion(patient: Page, nurse: Page, text: string) {
  await patient.getByTestId("composer").fill(text);
  const sent = patient.waitForResponse((response) =>
    response.request().method() === "POST" && response.url().endsWith("/messages"),
  );
  await patient.getByTestId("send").click();
  const response = await sent;
  expect(response.ok()).toBeTruthy();
  const message = await response.json();
  await expect(patient.getByTestId("chat")).toContainText(text);
  const received = nurse.locator(`[data-testid="staff-message"][data-msg-id="${message.id}"]`);
  await expect(received).toBeVisible();
  return received;
}

test.describe("Kiro patient + nurse journeys", () => {
  test("(a) login routes each role to its own screen", async ({ browser }) => {
    const patient = await openAs(browser, ACCOUNTS.lin, { width: 390, height: 844 });
    await patientReady(patient.page);
    await expect(patient.page.getByTestId("nurse-name")).toContainText("Aisha");
    await expect(patient.page.getByText("呼叫护士")).toBeVisible();

    const nurse = await openAs(browser, ACCOUNTS.aisha);
    await nurseReady(nurse.page);
    await expect(nurse.page.getByTestId("conversation-list")).toContainText("Mdm Lin");
    // Lin's nurse cannot see Tan.
    await expect(nurse.page.getByTestId("conversation-list")).not.toContainText("Mr Tan");

    // A patient visiting the staff console is sent back to the patient app (server decides the role).
    await patient.page.goto("/nurse");
    await expect(patient.page).toHaveURL(/\/patient/);
    await patient.ctx.close();
    await nurse.ctx.close();
  });

  test("(b) patient message reaches the nurse live, translated, original one tap away", async ({ browser }) => {
    const nurse = await openAs(browser, ACCOUNTS.aisha);
    await nurseReady(nurse.page);
    // Other families can have a more recent appointment. Open the sender's chart deliberately.
    await nurse.page.getByTestId("conv-mdm-lin").click();
    const patient = await openAs(browser, ACCOUNTS.lin, { width: 390, height: 844 });
    await patientReady(patient.page);

    const text = `我想问一下药品A要怎么吃？ (${Date.now() % 10000})`;
    const bubble = await sendQuestion(patient.page, nurse.page, text);

    // The nurse reads the English translation (live via translation.updated); the original is one tap away.
    await expect(bubble.getByTestId("message-translation")).toContainText("Translated", { timeout: 45_000 });
    await expect(bubble).not.toContainText("Translating…");
    await bubble.getByRole("button", { name: "Show original" }).click();
    await expect(bubble).toContainText(text);
    // No disclaimer banners.
    await expect(nurse.page.locator("body")).not.toContainText(/may be inaccurate|not reviewed|synthetic|mock/i);
    await patient.ctx.close();
    await nurse.ctx.close();
  });

  test("(c) Kiro suggests a reply → one-tap send; patient never receives the unsent draft", async ({ browser }) => {
    const patient = await openAs(browser, ACCOUNTS.lin, { width: 390, height: 844 });
    // Record every WebSocket frame the PATIENT receives.
    const frames: string[] = [];
    patient.page.on("websocket", (ws) => ws.on("framereceived", (f) => frames.push(String(f.payload))));
    await patientReady(patient.page);
    const nurse = await openAs(browser, ACCOUNTS.aisha);
    await nurseReady(nurse.page);
    await nurse.page.getByTestId("conv-mdm-lin").click();

    await sendQuestion(patient.page, nurse.page, `药品A每天吃几次？ (${Date.now() % 10000})`);
    await nurse.page.getByTestId("suggest-reply").click();

    const chip = nurse.page.getByTestId("reply-suggestion");
    await expect(chip).toHaveAttribute("data-status", "needs_review", { timeout: 90_000 });
    // Edit in place (a new revision is created server-side) before sending.
    const marker = `Please message us if you have questions (${Date.now() % 10000}).`;
    await chip.getByRole("button", { name: "Edit" }).click();
    const box = chip.getByTestId("reply-edit");
    await box.fill(`${await box.inputValue()} ${marker}`);
    await chip.getByRole("button", { name: "Save" }).click();
    await expect(chip).toHaveAttribute("data-status", "needs_review", { timeout: 60_000 });
    await expect(chip.getByTestId("reply-text")).toContainText(marker, { timeout: 60_000 });
    await nurse.page.screenshot({ path: `${SHOTS}/nurse-reply-suggestion-1440.png` });

    // Before sending: nothing about the draft reaches the patient.
    await patient.page.waitForTimeout(1500);
    expect(await patient.page.content()).not.toContain(marker);
    expect(frames.some((f) => f.includes("draft.updated"))).toBe(false);
    expect(frames.some((f) => f.includes(marker))).toBe(false);

    await chip.getByTestId("reply-send").click();
    await expect(nurse.page.getByTestId("reply-suggestion")).toHaveCount(0, { timeout: 30_000 });

    const approved = patient.page.getByTestId("approved-message").last();
    await expect(approved).toBeVisible({ timeout: 30_000 });
    await expect(approved.getByTestId("reviewed-by")).toContainText("Nurse Aisha");
    expect(frames.some((f) => f.includes("draft.updated"))).toBe(false);
    await patient.ctx.close();
    await nurse.ctx.close();
  });

  test("(d) patient calls nurse: rings, nurse accepts, both connected with real audio both ways", async ({ browser }) => {
    const nurse = await openAs(browser, ACCOUNTS.aisha);
    await nurseReady(nurse.page);
    const patient = await openAs(browser, ACCOUNTS.lin, { width: 390, height: 844 });
    await patientReady(patient.page);
    await expect(patient.page.getByTestId("nurse-presence")).toHaveAttribute("data-online", "true");

    await patient.page.getByTestId("call-nurse").click();
    await expect(patient.page.getByTestId("call-screen")).toBeVisible();
    await expect(patient.page.getByTestId("call-state")).toHaveAttribute("data-state", "ringing");
    await patient.page.screenshot({ path: `${SHOTS}/patient-calling-390.png` });

    const banner = nurse.page.getByTestId("incoming-call");
    await expect(banner).toBeVisible();
    await expect(banner.getByTestId("incoming-caller")).toHaveText("Mdm Lin");
    await nurse.page.screenshot({ path: `${SHOTS}/nurse-incoming-1440.png` });
    await banner.getByTestId("accept-call").click();

    await expect(nurse.page.getByTestId("call-state")).toHaveAttribute("data-state", "connected", { timeout: 45_000 });
    await expect(patient.page.getByTestId("call-state")).toHaveAttribute("data-state", "connected", { timeout: 45_000 });

    // Each side hears the other human (fake device emits a tone). The caption assistant is never listed.
    for (const p of [patient.page, nurse.page]) {
      await expect
        .poll(() => p.evaluate(() => window.__kiroCall?.remoteParticipants().length ?? 0), { timeout: 30_000 })
        .toBe(1);
      await expect
        .poll(() => p.evaluate(() => window.__kiroCall?.remoteAudioLevel() ?? 0), { timeout: 30_000, intervals: [500] })
        .toBeGreaterThan(0);
      const ids = await p.evaluate(() => window.__kiroCall?.remoteParticipants() ?? []);
      expect(ids.every((i) => !i.startsWith("kiro-assist:"))).toBe(true);
    }
    await patient.page.screenshot({ path: `${SHOTS}/patient-in-call-390.png` });
    await nurse.page.screenshot({ path: `${SHOTS}/nurse-in-call-1440.png` });

    await patient.page.getByTestId("end-call").click();
    await expect(nurse.page.getByTestId("staff-call-panel")).toHaveCount(0, { timeout: 20_000 });
    await expect.poll(() => nurse.page.evaluate(() => window.__kiroCall?.remoteParticipants().length ?? 0)).toBe(0);
    await patient.ctx.close();
    await nurse.ctx.close();
  });

  test("(e) nurse offline: patient call is not faked and offers message/callback", async ({ browser }) => {
    // Nurse Ben (Tan's nurse) has no open console in this test.
    const patient = await openAs(browser, ACCOUNTS.tan, { width: 390, height: 844 });
    await patientReady(patient.page);
    await patient.page.getByTestId("call-nurse").click();
    const un = patient.page.getByTestId("call-unanswered");
    await expect(un).toBeVisible();
    await expect(un).toHaveAttribute("data-reason", "staff_offline");
    await expect(patient.page.getByTestId("call-state")).toHaveCount(0);
    await patient.page.getByTestId("request-callback").click();
    await expect(patient.page.getByTestId("request-callback")).toHaveText(/Callback requested/);
    await patient.page.screenshot({ path: `${SHOTS}/patient-unanswered-390.png` });
    await patient.page.getByTestId("leave-message").click();
    await expect(patient.page.getByTestId("composer")).toBeFocused();
    await patient.ctx.close();
  });

  test("(f) Kiro proposes an appointment change → one tap → patient accepts → booked with reminders", async ({ browser }) => {
    const nurse = await openAs(browser, ACCOUNTS.aisha);
    await nurseReady(nurse.page);
    await nurse.page.getByTestId("conv-mdm-lin").click();
    const patient = await openAs(browser, ACCOUNTS.lin, { width: 390, height: 844 });
    await patientReady(patient.page);

    // The DB is shared between runs: if an offer from an earlier run is still waiting, let the patient decline it.
    const waiting = patient.page.getByTestId("offer-decline");
    for (let i = 0; i < 3 && (await waiting.count()); i++) {
      await waiting.last().click().catch(() => {});
      await expect(waiting).toHaveCount(0, { timeout: 5_000 }).catch(() => {});
    }

    const card = nurse.page.locator('[data-testid="suggestion-card"][data-status="pending"]').first();
    if (!(await card.count())) {
      await patient.page.getByTestId("composer").fill("我想把复诊改到星期四下午");
      await patient.page.getByTestId("send").click();
      // Kiro raises it proactively. (A request identical to one dismissed earlier is not raised again; then ask Kiro
      // for a proposal from the Patient section instead.)
      const raised = await card.waitFor({ timeout: 30_000 }).then(() => true, () => false);
      if (!raised) {
        await nurse.page.getByRole("tab", { name: /Patient/ }).click();
        await nurse.page.getByRole("button", { name: /^Change / }).first().click();
        await nurse.page.getByRole("menuitem", { name: /Reschedule/ }).click();
        await nurse.page.getByTestId("pick-slot").first().click();
      }
    }
    await expect(card).toBeVisible({ timeout: 30_000 });
    await expect(card.getByTestId("suggestion-slot")).toContainText(/Thu|Fri|Mon/);
    await expect(nurse.page.getByTestId("conv-mdm-lin").getByTestId("conv-kiro")).toBeVisible();
    await nurse.page.screenshot({ path: `${SHOTS}/nurse-suggestion-1440.png` });

    // Nothing reaches the patient before the staff tap.
    const offersBefore = await patient.page.getByTestId("offer-card").count();
    await patient.page.waitForTimeout(1000);
    await expect(patient.page.getByTestId("offer-card")).toHaveCount(offersBefore);
    await card.getByTestId("send-suggestion").click();
    await expect(nurse.page.locator('[data-testid="suggestion-status"][data-status="offered"]')).toBeVisible({ timeout: 15_000 });
    await expect(nurse.page.getByTestId("offer-message").last()).toBeVisible();

    await expect(patient.page.getByTestId("offer-card")).toHaveCount(offersBefore + 1, { timeout: 20_000 });
    const offer = patient.page.getByTestId("offer-card").last();
    await offer.getByTestId("offer-accept").click();
    const booked = nurse.page.locator('[data-testid="suggestion-status"][data-status="booked"]').first();
    await expect(booked).toBeVisible({ timeout: 30_000 });
    await expect(booked.getByTestId("reminder-plan")).toContainText("Reminder plan");
    await expect(nurse.page.getByTestId("offer-message").last()).toHaveAttribute("data-status", "booked");
    await nurse.page.screenshot({ path: `${SHOTS}/nurse-booked-1440.png` });
    await patient.ctx.close();
    await nurse.ctx.close();
  });

  test("screens: patient 390px and nurse 1440px", async ({ browser }) => {
    const patient = await openAs(browser, ACCOUNTS.lin, { width: 390, height: 844 });
    await patientReady(patient.page);
    await patient.page.waitForTimeout(800);
    await patient.page.screenshot({ path: `${SHOTS}/patient-390.png` });
    await patient.page.getByTestId("language-button").click();
    await expect(patient.page.getByTestId("language-list")).toBeVisible();
    await patient.page.waitForTimeout(400);
    await patient.page.screenshot({ path: `${SHOTS}/patient-language-390.png` });
    await patient.page.keyboard.press("Escape");

    const nurse = await openAs(browser, ACCOUNTS.aisha);
    await nurseReady(nurse.page);
    await nurse.page.waitForTimeout(800);
    await nurse.page.screenshot({ path: `${SHOTS}/nurse-1440.png` });
    for (const t of ["Wellbeing", "Patient"]) {
      await nurse.page.getByRole("tab", { name: new RegExp(t) }).click();
      await nurse.page.waitForTimeout(400);
      await nurse.page.screenshot({ path: `${SHOTS}/nurse-${t.toLowerCase()}-1440.png` });
    }
    const login = await browser.newPage({ viewport: { width: 390, height: 844 } });
    await login.goto("/login");
    await login.screenshot({ path: `${SHOTS}/login-390.png` });
    await patient.ctx.close();
    await nurse.ctx.close();
    void loginAs;
  });
});

const loginAs = login;
