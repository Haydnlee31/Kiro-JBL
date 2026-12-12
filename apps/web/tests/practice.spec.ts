import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { nurseReady, patientReady } from "./helpers";

test.skip(process.env.KIRO_PRACTICE_E2E !== "1", "Requires a disposable practice database");

async function startPatient(page: Page) {
  await page.goto("/login");
  await page.getByRole("button", { name: "Start practice" }).click();
  await patientReady(page);
}

async function enterCode(page: Page, code: string) {
  await page.goto("/login");
  await page.getByRole("button", { name: "Use a pairing code" }).click();
  await page.getByLabel("Pairing code").fill(code);
  await page.getByRole("button", { name: "Join clinic" }).click();
}

async function fitsScreen(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
}

test("packaged pages use fresh nonces and hide design routes", async ({ request }) => {
  test.skip(process.env.KIRO_STANDALONE_E2E !== "1", "Requires the standalone Next build");
  const first = await request.get("/login");
  const second = await request.get("/login");
  const policy = first.headers()["content-security-policy"];
  expect(policy).toMatch(/script-src 'self' 'nonce-[^']+' 'strict-dynamic'/);
  expect(policy).not.toContain("unsafe-eval");
  expect(policy).toContain("frame-ancestors 'none'");
  expect(policy).toContain(`connect-src 'self' ${process.env.WS_PUBLIC_URL}`);
  expect(policy).not.toBe(second.headers()["content-security-policy"]);
  expect(first.headers()["cache-control"]).toContain("no-store");
  expect((await request.get("/design")).status()).toBe(404);
  expect((await request.get("/api/v1/auth/options")).headers()["cache-control"]).toContain("no-store");
});

for (const [language, original] of [["ms", "Boleh saya tukar tarikh janji temu saya?"], ["zh", "请问我的预约可以改期吗？"]]) {
  test(`editable ${language} sample reaches the nurse in English and retains the original`, async ({ page }) => {
    await page.goto("/login");
    await page.getByLabel("Patient language").selectOption(language);
    await page.getByRole("button", { name: "Start practice" }).click();
    await patientReady(page);
    await page.getByTestId("practice-sample").click();
    await expect(page.getByTestId("composer")).toHaveValue(original);
    await page.getByTestId("send").click();
    await expect(page.getByTestId("chat")).toContainText(original);
    await page.getByTestId("switch-role").click();
    await nurseReady(page);
    const message = page.getByTestId("staff-message").last();
    await expect(message).toContainText("Could I reschedule my appointment?");
    await message.getByRole("button", { name: /Show original/ }).click();
    await expect(message).toContainText(original);
  });
}

test("switching practice roles clears every tab sharing the device", async ({ page, context }) => {
  await startPatient(page);
  await page.getByTestId("composer").fill("Unsent practice message");
  const other = await context.newPage();
  await other.goto("/patient");
  await patientReady(other);
  await other.getByTestId("switch-role").click();
  await Promise.all([nurseReady(page), nurseReady(other)]);
  await page.getByTestId("switch-role").click();
  for (const tab of [page, other]) {
    await patientReady(tab);
    await expect(tab.getByTestId("composer")).toHaveValue("");
    await expect(tab.getByTestId("conversation-list")).toHaveCount(0);
  }
});

test("private practice fits a phone, switches roles and isolates messages", async ({ page, browser }) => {
  await page.setViewportSize({ width: 320, height: 660 });
  await page.goto("/login");
  const start = page.getByRole("button", { name: "Start practice" });
  await expect(start).toBeVisible();
  await fitsScreen(page);
  const audit = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  expect(audit.violations.filter((issue) => ["critical", "serious"].includes(issue.impact ?? ""))).toEqual([]);
  await start.click();
  await patientReady(page);
  await fitsScreen(page);
  await page.getByTestId("call-nurse").click();
  await expect(page.getByText("Pair a device first")).toBeVisible();
  const text = `Is Thursday available? ${Date.now()}`;
  await page.getByTestId("composer").fill(text);
  await page.getByTestId("send").click();
  await expect(page.getByTestId("chat")).toContainText(text);
  await page.getByTestId("switch-role").click();
  await nurseReady(page);
  await fitsScreen(page);
  await page.getByTestId("conv-alex-tan").click();
  await expect(page.getByTestId("staff-message").last()).toContainText(text);
  const other = await browser.newPage();
  try {
    await startPatient(other);
    await expect(other.getByTestId("chat")).toContainText("Hi Alex");
    await expect(other.getByTestId("chat")).not.toContainText(text);
  } finally {
    await other.close();
  }
});

test("one-use pairing lets two devices make a voice call", async ({ page, browser }) => {
  const nurse = await browser.newPage({ permissions: ["microphone"] });
  const outsider = await browser.newPage();
  try {
    await startPatient(page);
    await page.getByTestId("pair-device").click();
    const code = await page.getByTestId("pairing-code").innerText();
    await page.getByRole("button", { name: "Done", exact: true }).click();
    await enterCode(nurse, code);
    await nurseReady(nurse);
    await enterCode(outsider, code);
    await expect(outsider.getByRole("alert").filter({ hasText: "already used" })).toBeVisible();
    await expect(page.getByTestId("nurse-presence")).toHaveAttribute("data-online", "true");
    await page.getByTestId("call-nurse").click();
    await nurse.getByTestId("incoming-call").getByTestId("accept-call").click();
    for (const side of [page, nurse]) {
      await expect(side.getByTestId("call-state")).toHaveAttribute("data-state", "connected");
      await expect.poll(() => side.evaluate(() => window.__kiroCall?.remoteAudioLevel())).toBeGreaterThan(0.001);
    }
    await expect(page.getByTestId("caption-consent")).toBeDisabled();
    await expect(nurse.getByTestId("staff-caption-consent")).toBeDisabled();
    await page.getByTestId("end-call").click();
    await expect(nurse.getByTestId("call-state")).toHaveCount(0);
  } finally {
    await nurse.close();
    await outsider.close();
  }
});
