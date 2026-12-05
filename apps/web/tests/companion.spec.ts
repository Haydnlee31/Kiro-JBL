import { expect, test } from "@playwright/test";
import { ACCOUNTS, nurseReady, openAs, patientReady } from "./helpers";

/**
 * Kiro Companion in real browsers: explicit opt-in, AI labelling, typed chat with the configured model, fixed-rule
 * safety reply with emergency number, urgent alert to the assigned nurse in real time, patient-confirmed check-in,
 * and an in-app nudge (never a call). Runs against the live stack (AI_MODE live or mock).
 */
test.describe.configure({ mode: "serial" });

test("companion: opt-in, chat, safety escalation to nurse, check-in confirmation", async ({ browser }) => {
  test.setTimeout(240_000);
  const nurse = await openAs(browser, ACCOUNTS.aisha);
  await nurseReady(nurse.page);
  const patient = await openAs(browser, ACCOUNTS.lin, { width: 390, height: 844 });
  await patientReady(patient.page);
  const p = patient.page;

  // The human nurse call stays the primary action; Kiro is a separate entry labelled as an AI companion.
  await expect(p.getByTestId("companion-entry")).toContainText(/AI 陪伴|AI companion/);
  // Opt-in first (another spec may already have opted Lin in; then turn it off to exercise onboarding again).
  const off = await p.evaluate(async () => {
    const me = await (await fetch("/api/v1/me")).json();
    const r = await fetch("/api/v1/companion/profile", { method: "PATCH", headers: { "content-type": "application/json", "x-kiro-csrf": me.csrf_token }, body: JSON.stringify({ enabled: false }) });
    return r.status;
  });
  expect(off).toBe(200);
  await p.reload();
  await patientReady(p);
  await p.getByTestId("open-companion").click();
  await expect(p.getByTestId("companion-onboarding")).toBeVisible();
  // Opt-in states plainly that Kiro is an AI and not a nurse, and that the care team sees check-ins (Amendment A).
  await expect(p.getByTestId("companion-onboarding")).toContainText(/人工智能|an AI/);
  await expect(p.getByTestId("companion-onboarding")).toContainText(/不是护士|not a nurse/);
  await expect(p.getByTestId("companion-onboarding")).toContainText(/护理团队|care team/);
  await p.screenshot({ path: "screenshots/companion-onboarding-390.png" });
  await p.getByTestId("enable-companion").click();

  const screen = p.getByTestId("companion-screen");
  await expect(screen).toBeVisible({ timeout: 20_000 });
  await expect(p.getByTestId("ai-label")).toContainText(/AI/);
  await expect(p.locator('[data-testid="companion-turn"][data-kind="opener"]')).toContainText(/Kiro/);

  // Typed chat (voice runs too, but the fake mic is a tone; typing keeps the test deterministic).
  if (!(await p.getByTestId("companion-input").isVisible())) await p.getByTestId("companion-type-toggle").click();
  await p.getByTestId("companion-input").fill("我今天心情不错，早上吃了一碗粥。");
  await p.getByTestId("companion-send").click();
  await expect(p.locator('[data-testid="companion-turn"][data-role="kiro"]')).toHaveCount(2, { timeout: 60_000 });
  await p.screenshot({ path: "screenshots/companion-chat-390.png" });

  // Fixed safety rule: never sent to the model; emergency number + nurse.
  await p.getByTestId("companion-input").fill("我刚才在浴室摔倒了，起不来");
  await p.getByTestId("companion-send").click();
  const safety = p.getByTestId("safety-card");
  await expect(safety).toBeVisible({ timeout: 20_000 });
  await expect(p.getByTestId("call-emergency")).toHaveAttribute("href", "tel:995");
  await p.screenshot({ path: "screenshots/companion-safety-390.png" });

  // The assigned nurse is alerted in real time with the patient's own words.
  const banner = nurse.page.getByTestId("urgent-alert-banner");
  await expect(banner).toBeVisible({ timeout: 20_000 });
  await expect(banner).toContainText("摔倒");
  await nurse.page.getByTestId("open-alert").click();
  const open = nurse.page.locator('[data-testid="alert-row"][data-severity="urgent"][data-status="open"]');
  await expect(open.first()).toBeVisible();
  await nurse.page.screenshot({ path: "screenshots/nurse-wellbeing-1440.png" });
  // Acknowledge every open urgent alert (earlier runs against the same DB may have left some open).
  for (let n = await open.count(); n > 0; n = await open.count()) {
    await open.first().getByTestId("ack-alert").click();
    await expect(open).toHaveCount(n - 1, { timeout: 10_000 });
  }
  await expect(nurse.page.locator('[data-testid="alert-row"][data-status="acknowledged"]').first()).toBeVisible();
  await expect(banner).toHaveCount(0);

  // End: the patient checks what Kiro noted and confirms it (read-back for the companion).
  // One check-in per patient per local day: if an earlier run already confirmed today's, the wrap-up just says thanks.
  const alreadyConfirmed = await p.evaluate(async () => (await (await fetch("/api/v1/companion")).json()).today?.status === "confirmed");
  await p.getByTestId("companion-end").click();
  if (alreadyConfirmed) {
    await p.getByTestId("companion-done").click();
    await expect(screen).toHaveCount(0, { timeout: 10_000 });
    await expect(p.getByTestId("companion-entry")).toContainText(/今天的问候已完成|check-in is done/);
    await nurse.ctx.close();
    await patient.ctx.close();
    return;
  }
  const confirm = p.getByTestId("checkin-confirm");
  await expect(confirm).toBeVisible({ timeout: 15_000 });
  // Something Kiro picked up from the conversation is pre-filled (exact fields depend on the live model).
  await expect(p.locator('[data-testid^="checkin-"][aria-pressed="true"]').first()).toBeVisible();
  await p.getByTestId("checkin-sleep-ok").click();
  await p.screenshot({ path: "screenshots/companion-checkin-390.png" });
  await p.getByTestId("checkin-confirm-button").click();
  await expect(screen).toHaveCount(0, { timeout: 10_000 });
  await expect(p.getByTestId("companion-entry")).toContainText(/今天的问候已完成|check-in is done/, { timeout: 10_000 });
  await expect(nurse.page.getByTestId("checkin-grid")).toContainText("ok", { timeout: 15_000 });

  await nurse.ctx.close();
  await patient.ctx.close();
});

test("companion: daily nudge arrives in-app at the patient's time (demo clock); Kiro never calls", async ({ browser }) => {
  const nurse = await openAs(browser, ACCOUNTS.aisha);
  await nurseReady(nurse.page);
  const patient = await openAs(browser, ACCOUNTS.lin, { width: 390, height: 844 });
  await patientReady(patient.page);
  const csrf = await nurse.page.evaluate(async () => (await (await fetch("/api/v1/me")).json()).csrf_token as string);
  const post = (path: string, body: unknown) =>
    nurse.page.evaluate(
      async ([path, body, csrf]) =>
        (await fetch(`/api${path}`, { method: "POST", headers: { "content-type": "application/json", "x-kiro-csrf": csrf as string }, body: JSON.stringify(body) })).json(),
      [path, body, csrf] as const,
    );
  // 10:00 Singapore time on a future day (after the default 09:30 reminder, outside quiet hours). Nudges are one per
  // patient per local day, so pick a random day ahead: reruns against the same database don't collide.
  const d = new Date(Date.now() + (2 + Math.floor(Math.random() * 60)) * 86_400_000);
  const ymd = d.toLocaleDateString("en-CA", { timeZone: "Asia/Singapore" });
  try {
    await post("/v1/demo/clock", { mode: "fixed", at: `${ymd}T10:00:00+08:00` });
    const r = await post("/v1/demo/run-scheduler", {});
    expect(r.nudges).toBe(1);
    const banner = patient.page.getByTestId("nudge-banner");
    await expect(banner).toBeVisible({ timeout: 15_000 });
    await expect(banner).toContainText("Kiro");
    await expect(patient.page.getByTestId("call-screen")).toHaveCount(0); // a nudge is never a call
    await patient.page.screenshot({ path: "screenshots/companion-nudge-390.png" });
    await patient.page.getByTestId("nudge-dismiss").click();
    await expect(banner).toHaveCount(0);
  } finally {
    await post("/v1/demo/clock", { mode: "real" });
  }
  await nurse.ctx.close();
  await patient.ctx.close();
});
