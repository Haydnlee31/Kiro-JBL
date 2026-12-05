import { type Browser, type BrowserContext, type Page, expect } from "@playwright/test";

export const ACCOUNTS = {
  lin: "patient.lin@demo.kiro",
  tan: "patient.tan@demo.kiro",
  lim: "patient.lim@demo.kiro",
  aisha: "nurse.aisha@demo.kiro",
  ben: "nurse.ben@demo.kiro",
} as const;

export async function login(page: Page, email: string) {
  await page.goto("/login");
  await page.getByTestId(`demo-${email.split("@")[0]}`).click();
}

/** A separate browser context = a separate person with their own session cookie. */
export async function openAs(browser: Browser, email: string, viewport = { width: 1440, height: 900 }) {
  const ctx: BrowserContext = await browser.newContext({ viewport, permissions: ["microphone"] });
  const page = await ctx.newPage();
  page.on("pageerror", (e) => console.log(`[${email}] pageerror: ${e.message}`));
  page.on("console", (m) => {
    if (m.type() === "error") console.log(`[${email}] console.error: ${m.text().slice(0, 300)}`);
  });
  await login(page, email);
  return { ctx, page };
}

export async function nurseReady(page: Page) {
  await expect(page).toHaveURL(/\/nurse/);
  await expect(page.getByTestId("stream-status")).toHaveAttribute("data-status", "open");
}

export async function patientReady(page: Page) {
  await expect(page).toHaveURL(/\/patient/);
  await expect(page.getByTestId("call-nurse")).toBeVisible();
}
