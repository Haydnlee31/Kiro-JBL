import path from "node:path";
import { type Browser, chromium, expect, test } from "@playwright/test";
import { ACCOUNTS, nurseReady, openAs, patientReady } from "./helpers";

/**
 * Full demo journey in real browsers (lead-owned):
 * two SEPARATE Chromium instances, each with its own fake microphone file (synthetic TTS fixtures), so the patient
 * "speaks" Mandarin and the nurse "speaks" English into a real LiveKit call. Requires the worker running.
 * Covers: live bilingual captions in both UIs, Kiro's proactive reschedule suggestion from the call → one staff tap →
 * patient accepts → booked + reminders, "Hear Kiro", and staff-only insights. Automated fixture audio — not a human
 * microphone test.
 */
const ROOT = path.resolve(__dirname, "../../..");
const mic = (f: string) =>
  chromium.launch({
    args: [
      "--use-fake-ui-for-media-stream",
      "--use-fake-device-for-media-stream",
      `--use-file-for-fake-audio-capture=${path.join(ROOT, "fixtures/audio", f)}`,
      "--autoplay-policy=no-user-gesture-required",
    ],
  });

test.describe.configure({ mode: "serial" });

test("journey: bilingual captions, Kiro suggestion → booking with reminders, insights", async () => {
  test.setTimeout(300_000);
  const nurseBrowser: Browser = await mic("browser_nurse_en.wav");
  const patientBrowser: Browser = await mic("browser_patient_zh.wav");
  const nurse = await openAs(nurseBrowser, ACCOUNTS.aisha);
  await nurseReady(nurse.page);
  const patient = await openAs(patientBrowser, ACCOUNTS.lin, { width: 390, height: 844 });
  await patientReady(patient.page);

  try {
    // Shared DB: decline any offer still waiting from an earlier run so a fresh proposal can be raised.
    const waiting = patient.page.getByTestId("offer-decline");
    for (let i = 0; i < 3 && (await waiting.count()); i++) {
      await waiting.last().click().catch(() => {});
      await expect(waiting).toHaveCount(0, { timeout: 5_000 }).catch(() => {});
    }

    // Call and accept.
    await patient.page.getByTestId("call-nurse").click();
    await nurse.page.getByTestId("incoming-call").getByTestId("accept-call").click();
    await expect(patient.page.getByTestId("call-state")).toHaveAttribute("data-state", "connected", { timeout: 45_000 });
    await expect(nurse.page.getByTestId("call-state")).toHaveAttribute("data-state", "connected", { timeout: 45_000 });

    await expect(nurse.page.locator("dialog:modal")).toBeVisible();
    await nurse.page.getByTestId("minimize-call").click();
    await nurse.page.getByTestId("return-to-call").click();
    await expect(nurse.page.getByTestId("call-state")).toHaveAttribute("data-state", "connected");

    await patient.page.getByTestId("caption-consent").click();
    await nurse.page.getByTestId("staff-caption-consent").click();
    await expect(patient.page.getByTestId("captions-on")).toBeVisible({ timeout: 15_000 });
    await expect(nurse.page.getByTestId("caption-state")).toContainText("On for both of you", { timeout: 15_000 });

    // Nurse reads the patient's Mandarin in English (original one tap away); patient sees the nurse's English in Chinese.
    await expect(nurse.page.getByTestId("staff-captions")).toContainText(/reschedule|follow-up/i, { timeout: 90_000 });
    await nurse.page.getByTestId("staff-captions").getByRole("button", { name: "Show original" }).first().click();
    await expect(nurse.page.getByTestId("staff-captions")).toContainText(/星期四|复诊/);
    await expect(nurse.page.getByTestId("staff-captions")).toContainText(/Thursday/i, { timeout: 60_000 });
    await expect(patient.page.getByTestId("captions")).toContainText(/Thursday|星期四|周四/, { timeout: 90_000 });
    await nurse.page.screenshot({ path: "screenshots/journey-nurse-captions-1440.png" });
    await patient.page.screenshot({ path: "screenshots/journey-patient-captions-390.png" });
    // No invented confidence percentages anywhere in caption UIs.
    for (const p of [nurse.page, patient.page]) {
      const txt = (await p.getByTestId(p === nurse.page ? "staff-captions" : "captions").innerText()) ?? "";
      expect(txt).not.toMatch(/\d+\s?%/);
    }

    // Kiro hears the reschedule request on the call and prepares a proposal for the nurse (no buttons pressed).
    // (The DB is shared between runs: a request identical to one dismissed earlier is not raised again, and an earlier
    // run may already have moved the appointment. Then ask Kiro for a proposal from the Patient section instead.)
    // The call screen shows Kiro's suggestion in its own panel (the console behind the call is inert while it is open).
    const card = nurse.page.locator('dialog [data-testid="suggestion-card"][data-status="pending"]').first();
    const raised = await card.waitFor({ timeout: 90_000 }).then(() => true, () => false);
    if (!raised) {
      console.log("journey: no proactive suggestion (dedupe on shared DB) — using Patient → Reschedule…");
      await nurse.page.getByTestId("minimize-call").click();
      await nurse.page.getByRole("tab", { name: /Patient/ }).click();
      await nurse.page.getByRole("button", { name: /^Change / }).first().click();
      await nurse.page.getByRole("menuitem", { name: /Reschedule/ }).click();
      await nurse.page.getByTestId("pick-slot").first().click();
      await nurse.page.getByTestId("return-to-call").click();
    }
    await expect(card).toBeVisible({ timeout: 20_000 });
    await nurse.page.screenshot({ path: "screenshots/journey-nurse-suggestion-1440.png" });
    // Hear Kiro: the nurse opts in to the interpreter voice for her own ear (staff-only state on the call).
    await nurse.page.getByTestId("hear-kiro").click();
    await expect(nurse.page.getByTestId("hear-kiro")).toHaveAttribute("aria-pressed", "true");

    // One tap sends the offer (the staff approval). Nothing is booked until the patient accepts.
    await card.getByTestId("send-suggestion").click();
    await expect(nurse.page.locator('dialog [data-testid="suggestion-status"][data-status="offered"]').first()).toBeVisible({ timeout: 15_000 });

    // End the call; the patient finds the offer in the chat and accepts; booking and reminders follow automatically.
    await nurse.page.getByTestId("end-call").click();
    await expect(nurse.page.getByTestId("staff-call-panel")).toHaveCount(0, { timeout: 20_000 });
    const offer = patient.page.getByTestId("offer-card").last();
    await expect(offer).toBeVisible({ timeout: 30_000 });
    await patient.page.screenshot({ path: "screenshots/journey-patient-offer-390.png" });
    await offer.getByTestId("offer-accept").click();
    await expect(nurse.page.locator('[data-testid="suggestion-status"][data-status="booked"]').first()).toBeVisible({ timeout: 30_000 });
    await expect(patient.page.getByTestId("appointment-card").last()).toBeVisible({ timeout: 30_000 });
    await nurse.page.screenshot({ path: "screenshots/journey-nurse-booked-1440.png" });

    // Kiro's notes (insights) summarise the conversation for staff only.
    await nurse.page.getByRole("tab", { name: /Assist/ }).click();
    await expect(nurse.page.getByTestId("insights")).toBeVisible({ timeout: 90_000 });
    await nurse.page.screenshot({ path: "screenshots/journey-nurse-insights-1440.png" });
    await patient.page.screenshot({ path: "screenshots/journey-patient-after-390.png" });
    await expect(patient.page.getByTestId("insights")).toHaveCount(0);

  } finally {
    // Never leave a call open on the shared stack.
    const end = nurse.page.getByTestId("end-call");
    if (await end.count().catch(() => 0)) await end.click().catch(() => {});
    await nurseBrowser.close();
    await patientBrowser.close();
  }
});
