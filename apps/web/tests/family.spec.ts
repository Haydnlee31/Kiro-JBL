import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import type { FamilyLink } from "../lib/family";
import { ACCOUNTS, openAs, patientReady } from "./helpers";

test("a caregiver sees only a released recap; the patient can revoke an open dashboard", async ({
  browser,
}, testInfo) => {
  const stamp = Date.now().toString(36);
  const owner = "Mei " + stamp;
  const name = "Garden companion " + stamp;
  const caregiver = await browser.newContext({ viewport: { width: 1440, height: 920 } });
  const mei = await caregiver.newPage();
  const dad = await openAs(browser, ACCOUNTS.tan, { width: 390, height: 844 });
  const patient = dad.page;
  try {
    await patientReady(patient);
    await patient.getByTestId("patient-settings").click();
    await patient.getByTestId("family-settings").click();
    await patient.getByRole("button", { name: "Create invitation code" }).click();
    const code = await patient.getByTestId("family-invitation-code").innerText();
    await mei.goto("/caregiver/signup");
    await mei.getByLabel("Your name").fill(owner);
    await mei.getByLabel("Email", { exact: true }).fill("mei." + stamp + "@demo.kiro");
    await mei.getByLabel("Password").fill("kiro-family-demo");
    await mei.getByRole("button", { name: "Create account", exact: true }).click();
    await mei.getByLabel("Invitation code", { exact: true }).fill(code);
    const claiming = mei.waitForResponse((r) => r.url().endsWith("/family/invitations/accept") && r.ok());
    await mei.getByRole("button", { name: "Request connection" }).click();
    const claim: FamilyLink = await (await claiming).json();
    await expect(mei).toHaveURL((url) => url.hash === "#member=" + claim.id);
    await expect(mei.getByText("Waiting for their confirmation").first()).toBeVisible();
    const connection = patient.getByRole("heading", { name: owner, exact: true }).locator("..");
    await connection.getByRole("button", { name: "Confirm connection" }).click();
    await connection.getByRole("switch", { name: /Family companion recaps/ }).click();
    await expect(connection.getByRole("switch", { name: /Family companion recaps/ })).toBeChecked();
    await mei.getByLabel("Companion name").fill(name);
    await mei.getByRole("button", { name: "Create companion", exact: true }).click();
    await expect(mei.getByRole("heading", { name, exact: true })).toBeVisible();
    await expect(mei.getByTestId("family-avatar")).toBeVisible();
    const fixture = mei.getByRole("button", { name: "Set up sample preview" });
    if (await fixture.isVisible()) {
      await fixture.click();
      const studio = mei.getByRole("dialog");
      await studio.getByRole("switch", { name: "Use the synthetic sample for this companion" }).click();
      await studio.getByRole("button", { name: "Create sample preview" }).click();
      await mei.getByRole("button", { name: "Listen to preview" }).click();
      await expect(mei.getByRole("switch", { name: /^Enable sample voice/ })).toBeEnabled({ timeout: 20000 });
      await mei.getByRole("switch", { name: /^Enable sample voice/ }).click();
      await expect(mei.getByRole("switch", { name: /^Enable sample voice/ })).toBeChecked();
    }
    await mei.screenshot({ path: testInfo.outputPath("caregiver-desktop.png") });
    const audit = await new AxeBuilder({ page: mei })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
      .analyze();
    expect(
      audit.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id),
    ).toEqual([]);
    await mei.setViewportSize({ width: 768, height: 900 });
    expect(await mei.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(768);
    await mei.screenshot({ path: testInfo.outputPath("caregiver-tablet.png"), animations: "disabled" });
    await mei.setViewportSize({ width: 390, height: 844 });
    await expect(mei.getByRole("heading", { name, exact: true })).toBeVisible();
    expect(await mei.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    await mei.getByRole("button", { name: "Account", exact: true }).click();
    await mei.getByRole("menuitem", { name: "中文", exact: true }).click();
    await expect(mei.getByRole("heading", { name: "家属陪伴助手", exact: true })).toBeVisible();
    await mei.screenshot({ path: testInfo.outputPath("caregiver-mobile.png"), animations: "disabled" });
    await mei.getByRole("button", { name: "账号", exact: true }).click();
    await mei.getByRole("menuitem", { name: "English", exact: true }).click();
    await mei.setViewportSize({ width: 1440, height: 920 });
    await patient.getByRole("dialog").getByRole("button", { name: "Close", exact: true }).click();
    const familyEntry = patient.getByTestId("family-agent-entry").filter({ hasText: name });
    await expect(familyEntry.getByTestId("family-avatar")).toBeVisible();
    await expect(patient.getByTestId("open-companion").getByTestId("family-avatar")).toHaveCount(0);
    await familyEntry.click();
    const preflight = patient.getByRole("dialog");
    await expect(preflight.getByTestId("family-avatar")).toBeVisible();
    await expect(preflight.getByText("Family companion recaps", { exact: true })).toBeVisible();
    await expect(preflight.getByRole("button", { name: "Call nurse" })).toBeVisible();
    await patient.screenshot({ path: testInfo.outputPath("patient-disclosure.png"), animations: "disabled" });
    await preflight.getByRole("button", { name: "Start text chat", exact: true }).click();
    await expect(patient.getByTestId("companion-screen")).toBeVisible();
    const familyScreen = patient.getByTestId("companion-screen");
    await expect(familyScreen.getByTestId("family-avatar")).toBeVisible();
    await expect(familyScreen.getByTestId("kiro-orb")).toHaveCount(0);
    await patient.getByTestId("companion-input").fill("I walked through the garden with my sister today.");
    await patient.getByTestId("companion-send").click();
    await expect(patient.locator('[data-testid="companion-turn"][data-role="kiro"]')).toHaveCount(2);
    await patient.getByTestId("companion-end").click();
    const skip = patient.getByRole("button", { name: "Skip this check-in" });
    const review = patient.getByRole("heading", { name: "Review before sharing" });
    await expect(skip.or(review)).toBeVisible();
    if (await skip.isVisible()) await skip.click();
    await expect(review).toBeVisible();
    await expect(mei.getByText("Nothing shared yet.")).toBeVisible();
    await patient.getByRole("switch", { name: "Share this recap" }).click();
    await patient.getByRole("button", { name: "Share selected" }).click();
    await expect(mei.getByText(/walked through the garden/)).toBeVisible();
    await patient.getByTestId("patient-settings").click();
    await patient.getByTestId("family-settings").click();
    await connection.getByRole("button", { name: "End this connection" }).click();
    await connection.getByRole("button", { name: "End connection", exact: true }).click();
    await expect(mei.getByText(/walked through the garden/)).toHaveCount(0);
    await expect(mei.getByRole("heading", { name: "Connect with your family member" })).toBeVisible();
  } finally {
    await caregiver.close();
    await dad.ctx.close();
  }
});
