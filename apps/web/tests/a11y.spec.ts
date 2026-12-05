import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { ACCOUNTS, nurseReady, openAs, patientReady } from "./helpers";

/** Automated WCAG 2.1 AA audit (axe-core) of key screens. Automated checks catch a subset of issues only. */
async function audit(page: import("@playwright/test").Page, name: string) {
  const r = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  const serious = r.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
  for (const v of r.violations) {
    console.log(`[a11y ${name}] ${v.impact} ${v.id}: ${v.help} (${v.nodes.length}) e.g. ${v.nodes[0]?.target}`);
  }
  // Soft: one screen's failure must not hide the others (patient and nurse screens are owned by different people).
  expect.soft(serious, `${name}: serious/critical axe violations`).toEqual([]);
}

test("a11y: login, patient and nurse screens", async ({ browser }) => {
  const nurse = await openAs(browser, ACCOUNTS.aisha);
  await nurseReady(nurse.page);
  const patient = await openAs(browser, ACCOUNTS.lin, { width: 390, height: 844 });
  await patientReady(patient.page);
  await audit(patient.page, "patient-chat");
  await patient.page.getByTestId("open-appointments").click();
  await patient.page.waitForTimeout(600); // let the sheet finish rising before measuring contrast
  await audit(patient.page, "patient-visits");
  await patient.page.keyboard.press("Escape");
  await audit(nurse.page, "nurse-console");
  await patient.page.getByTestId("call-nurse").click();
  await nurse.page.getByTestId("incoming-call").getByTestId("accept-call").click();
  await expect(patient.page.getByTestId("call-state")).toHaveAttribute("data-state", "connected", { timeout: 45_000 });
  await audit(patient.page, "patient-call");
  await audit(nurse.page, "nurse-call");
  await patient.page.getByTestId("caption-consent").click();
  await nurse.page.getByTestId("staff-caption-consent").click();
  await expect(patient.page.getByTestId("captions-on")).toBeVisible({ timeout: 15_000 });
  await expect(patient.page.getByTestId("hear-kiro")).toBeVisible({ timeout: 15_000 });
  await patient.page.getByTestId("hear-kiro").click();
  await expect(patient.page.getByTestId("original-volume-toggle")).toBeVisible();
  await patient.page.getByTestId("original-volume-toggle").click();
  await patient.page.waitForTimeout(400);
  await audit(patient.page, "patient-call-captions-kiro");
  await patient.page.getByTestId("end-call").click();
  const anonCtx = await browser.newContext();
  const anon = await anonCtx.newPage();
  await anon.goto("/login");
  await audit(anon, "login");
  await nurse.ctx.close();
  await patient.ctx.close();
});

test("a11y: Kiro Companion onboarding, chat and nurse wellbeing", async ({ browser }) => {
  const nurse = await openAs(browser, ACCOUNTS.aisha);
  await nurseReady(nurse.page);
  const patient = await openAs(browser, ACCOUNTS.lin, { width: 390, height: 844 });
  await patientReady(patient.page);
  const p = patient.page;
  await p.getByTestId("open-companion").click();
  if (await p.getByTestId("companion-onboarding").isVisible()) {
    // Measure the disclosure at its displayed opacity after the dialog and backdrop enter.
    await p.getByRole("dialog").evaluate(async (dialog) => {
      const animations = [...dialog.getAnimations(), ...(dialog.parentElement?.getAnimations() ?? [])];
      await Promise.allSettled(animations.map((animation) => animation.finished));
    });
    await audit(p, "companion-onboarding");
    await p.getByTestId("enable-companion").click();
  }
  await expect(p.getByTestId("companion-screen")).toBeVisible({ timeout: 20_000 });
  await audit(p, "companion-chat");
  await p.getByTestId("companion-end").click();
  await nurse.page.getByRole("tab", { name: /Wellbeing/ }).click();
  await expect(nurse.page.getByTestId("wellbeing")).toBeVisible();
  await audit(nurse.page, "nurse-wellbeing");
  await nurse.ctx.close();
  await patient.ctx.close();
});
