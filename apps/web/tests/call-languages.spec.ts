import path from "node:path";
import { type Browser, chromium, expect, test } from "@playwright/test";
import { ACCOUNTS, nurseReady, openAs, patientReady } from "./helpers";

/**
 * The human call screen in every patient language with the selected audio transport.
 * Each person has a fake microphone playing a synthetic fixture (macOS / TTS voices; not real people).
 *  - Both people opt into captions for the call.
 *  - Different languages (Mandarin, Malay): the nurse's English is shown translated into the patient's language, the
 *    nurse reads the patient in English, and Kiro offers "Listen to Kiro" / "Hear Kiro" once.
 *  - Same language (English): no translation, and no offer.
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

const CASES = [
  { lang: "zh", name: "Mandarin", patient: ACCOUNTS.lin, nurse: ACCOUNTS.aisha, audio: "browser_patient_zh.wav", translated: true },
  { lang: "ms", name: "Malay", patient: "patient.siti@demo.kiro", nurse: ACCOUNTS.aisha, audio: "browser_patient_ms.wav", translated: true },
  { lang: "en", name: "English", patient: ACCOUNTS.tan, nurse: ACCOUNTS.ben, audio: "browser_patient_en.wav", translated: false },
] as const;

test.describe.configure({ mode: "serial" });

for (const c of CASES) {
  test(`call screen in ${c.name}: caption opt-in${c.translated ? ", translated, Listen to Kiro offered" : ", no translation, no offer"}`, async () => {
    test.setTimeout(240_000);
    const nurseBrowser: Browser = await mic("browser_nurse_en.wav");
    const patientBrowser: Browser = await mic(c.audio);
    const nurse = await openAs(nurseBrowser, c.nurse);
    await nurseReady(nurse.page);
    const patient = await openAs(patientBrowser, c.patient, { width: 390, height: 844 });
    await patientReady(patient.page);
    const p = patient.page;
    try {
      await p.getByTestId("call-nurse").click();
      await nurse.page.getByTestId("incoming-call").getByTestId("accept-call").click();
      await expect(p.getByTestId("call-state")).toHaveAttribute("data-state", "connected", { timeout: 45_000 });

      await p.getByTestId("caption-consent").click();
      await nurse.page.getByTestId("staff-caption-consent").click();
      await expect(p.getByTestId("captions-on")).toBeVisible({ timeout: 15_000 });
      await expect(p.getByTestId("caption-consent-off")).toBeVisible();
      await expect(nurse.page.getByTestId("caption-state")).toContainText("On for both of you", { timeout: 15_000 });

      // The patient's own words, as said; the nurse reads them (in English when translated).
      await expect(p.locator('[data-testid="caption"][data-speaker="me"]').first()).toBeVisible({ timeout: 90_000 });
      await expect(nurse.page.getByTestId("staff-captions")).toContainText(/Thursday/i, { timeout: 90_000 });

      const theirs = p.locator('[data-testid="caption"][data-speaker="other"][data-state="final"]');
      await expect(theirs.first()).toBeVisible({ timeout: 90_000 });
      if (c.translated) {
        // The nurse's English arrives translated into the patient's language, original one tap away.
        const line = theirs.locator(`[lang="${c.lang}"]`).first();
        await expect(line).toBeVisible({ timeout: 60_000 });
        if (c.lang === "zh") await expect(line).toHaveText(/[一-鿿]/);
        await line.click();
        await expect(theirs.locator('[lang="en"]').first()).toBeVisible();

        // Kiro offers Listen once, a few seconds later; turning it on starts the interpreter for the patient.
        await expect(p.getByTestId("listen-nudge")).toBeVisible({ timeout: 15_000 });
        await p.screenshot({ path: `screenshots/call-${c.lang}-patient-390.png` });
        await p.getByTestId("listen-nudge-on").click();
        await expect(p.getByTestId("listen-nudge")).toHaveCount(0);
        await expect(p.getByTestId("hear-kiro")).toHaveAttribute("aria-pressed", "true");
        await expect.poll(() => p.evaluate(() => window.__kiroCall?.interpreter?.().active ?? false), { timeout: 20_000 }).toBe(true);
        await expect(p.getByTestId("original-volume-toggle")).toBeVisible();

        // The nurse gets the matching tip for Hear Kiro.
        await expect(nurse.page.getByTestId("hear-kiro-nudge")).toBeVisible({ timeout: 15_000 });
        await nurse.page.getByTestId("hear-kiro-nudge-later").click();
        await expect(nurse.page.getByTestId("hear-kiro-nudge")).toHaveCount(0);
      } else {
        // Same language: shown as said, and Kiro does not interrupt with an offer.
        await expect(theirs.first().locator('[lang="en"]')).toBeVisible();
        await p.waitForTimeout(6_000);
        await expect(p.getByTestId("listen-nudge")).toHaveCount(0);
        await expect(nurse.page.getByTestId("hear-kiro-nudge")).toHaveCount(0);
        await p.screenshot({ path: `screenshots/call-${c.lang}-patient-390.png` });
      }
      await nurse.page.screenshot({ path: `screenshots/call-${c.lang}-nurse-1440.png` });

      // No invented confidence numbers in either caption view.
      expect(await p.getByTestId("captions").innerText()).not.toMatch(/\d+\s?%/);
      await p.getByTestId("end-call").click();
      await expect(nurse.page.getByTestId("staff-call-panel")).toHaveCount(0, { timeout: 20_000 });
      await nurse.page.getByTestId("settings-menu").click();
      await nurse.page.getByTestId("sign-out").click();
      await expect(nurse.page).toHaveURL(/\/login/);
    } finally {
      const end = p.getByTestId("end-call");
      if (await end.count().catch(() => 0)) await end.click().catch(() => {});
      await nurseBrowser.close();
      await patientBrowser.close();
    }
  });
}
