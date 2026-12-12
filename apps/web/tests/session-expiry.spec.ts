import { expect, test, type Page, type WebSocketRoute } from "@playwright/test";
import { signIn } from "./family-fixtures";
import { ACCOUNTS, login, nurseReady, patientReady } from "./helpers";

async function signedOut(page: Page) {
  await expect(page).toHaveURL(/\/login$/);
  await expect(page.getByTestId("login-submit")).toBeVisible();
  await expect(page.getByTestId("chat")).toHaveCount(0);
  await expect(page.getByTestId("conversation-list")).toHaveCount(0);
}

test("anonymous navigation and incorrect credentials leave a usable sign-in form", async ({ page }) => {
  await page.goto("/nurse");
  await signedOut(page);
  await page.getByLabel("Email", { exact: true }).fill(ACCOUNTS.lin);
  await page.getByLabel("Password", { exact: true }).fill("not-the-password");
  await page.getByTestId("login-submit").click();
  await expect(page.getByRole("alert").filter({ hasText: "Email or password is incorrect" })).toBeVisible();
  await expect(page.getByLabel("Email", { exact: true })).toHaveValue(ACCOUNTS.lin);
  await page.getByTestId("demo-patient.lin").click();
  await patientReady(page);
});

test("revocation clears both patient tabs even if one login navigation fails", async ({ page, context }) => {
  const patient = await signIn(page.request, ACCOUNTS.lin);
  await page.goto("/patient");
  await patientReady(page);
  await page.getByTestId("composer").fill("Private draft");
  const sibling = await context.newPage();
  await sibling.goto("/patient");
  await patientReady(sibling);
  await page.route("**/login", (route) => route.fulfill({ status: 204 }), { times: 1 });
  await patient("POST", "auth/logout");
  const redirect = page.waitForResponse((response) => response.url().endsWith("/login") && response.request().isNavigationRequest());
  await page.getByTestId("send").click();
  expect((await redirect).status()).toBe(204);
  await expect(page).toHaveURL(/\/patient$/);
  await expect(page.getByTestId("chat")).toHaveCount(0);
  await expect(page.getByTestId("composer")).toHaveCount(0);
  await signedOut(sibling);
  await page.reload();
  await signedOut(page);
});

test("a denied action preserves the draft but a rotated same-user cookie clears it", async ({ page }) => {
  await login(page, ACCOUNTS.tan);
  await patientReady(page);
  await page.getByTestId("composer").fill("Draft from the first session");
  await page.route("**/conversations/*/messages", (route) => route.fulfill({
    status: 403, json: { error: { code: "forbidden", message: "Not allowed" } },
  }), { times: 1 });
  await page.getByTestId("send").click();
  await expect(page.getByRole("alert").filter({ hasText: "Not sent" })).toBeVisible();
  await expect(page.getByTestId("composer")).toHaveValue("Draft from the first session");
  await signIn(page.request, ACCOUNTS.tan);
  await page.getByTestId("send").click();
  await expect(page.getByTestId("composer")).toHaveValue("");
  await patientReady(page);
  await expect(page.getByTestId("chat")).not.toContainText("Draft from the first session");
});

test("staff expiry clears an idle inbox without another server response", async ({ page }) => {
  await page.clock.install();
  await page.route("**/api/v1/me", async (route) => {
    const response = await route.fetch();
    const account = await response.json();
    await route.fulfill({ response, json: { ...account, session_expires_at: new Date(Date.now() + 60_000).toISOString() } });
  });
  await login(page, ACCOUNTS.aisha);
  await nurseReady(page);
  await expect(page.getByTestId("conversation-list")).toContainText("Mdm Lin");
  await page.route("**/api/v1/me", (route) => route.abort());
  await page.clock.fastForward(65_000);
  await signedOut(page);
});

test("an authenticated socket rejection verifies the session without waiting for retries", async ({ page }) => {
  let socket: WebSocketRoute | undefined;
  await page.routeWebSocket(/\/v1\/events\?/, (connection) => { socket = connection; });
  const staff = await signIn(page.request, ACCOUNTS.aisha);
  await page.goto("/nurse");
  await nurseReady(page);
  await staff("POST", "auth/logout");
  await page.route("**/api/v1/events/ticket", (route) => route.abort());
  await socket!.close({ code: 4001 });
  await signedOut(page);
});

test("an unauthorized ticket request ends the staff session rather than showing a reconnecting inbox", async ({ page }) => {
  await signIn(page.request, ACCOUNTS.aisha);
  await page.route("**/api/v1/events/ticket", (route) => route.fulfill({ status: 401 }));
  await page.goto("/nurse");
  await signedOut(page);
});

test("an idle tab notices a changed cookie even without a storage or socket event", async ({ page }) => {
  await page.clock.install();
  await page.routeWebSocket(/\/v1\/events\?/, () => {});
  await signIn(page.request, ACCOUNTS.aisha);
  await page.goto("/nurse");
  await nurseReady(page);
  await page.waitForLoadState("networkidle");
  await signIn(page.request, ACCOUNTS.lin);
  await page.clock.fastForward(31_000);
  await patientReady(page);
  await expect(page.getByTestId("conversation-list")).toHaveCount(0);
});

test("another tab's sign-in changes roles and sign-out clears both workspaces", async ({ page, context }) => {
  await login(page, ACCOUNTS.lin);
  await patientReady(page);
  const other = await context.newPage();
  await login(other, ACCOUNTS.aisha);
  for (const tab of [page, other]) {
    await nurseReady(tab);
    await expect(tab.getByTestId("chat")).toHaveCount(0);
  }
  await other.getByTestId("settings-menu").click();
  await other.getByTestId("sign-out").click();
  await Promise.all([signedOut(other), signedOut(page)]);
});

test("a frozen caregiver page stays hidden until its cookie is checked on restoration", async ({ page }) => {
  const caregiver = await signIn(page.request, `care.expiry.${Date.now()}@demo.kiro`, true);
  await page.goto("/caregiver");
  const account = page.getByRole("button", { name: "Family reviewer account" });
  await expect(account).toBeVisible();
  await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent("pagehide", { persisted: true })));
  await expect(account).toBeHidden();
  await caregiver("POST", "auth/logout");
  await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true })));
  await signedOut(page);
  await expect(page.getByText("Family reviewer", { exact: true })).toHaveCount(0);
});
