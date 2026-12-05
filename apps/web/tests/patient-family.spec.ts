import { expect, test, type Browser, type Page } from "@playwright/test";
import type { ApiSchema, Me } from "@kiro/contracts";
import { ACCOUNTS, nurseReady, openAs, patientReady } from "./helpers";

async function setupFamily(browser: Browser, patient: Page) {
  const caregiver = await browser.newContext();
  const owner = "Aster " + crypto.randomUUID().slice(0, 8);
  const name = "Orchid " + owner;
  const member = await caregiver.request.post("/api/v1/auth/caregiver/signup", {
    data: {
      display_name: owner,
      email: owner.replace(" ", ".") + "@demo.kiro",
      password: "kiro-family-demo",
    },
  });
  expect(member.ok()).toBeTruthy();
  const mei = (await member.json()) as Me;
  const me = (await (await patient.request.get("/api/v1/me")).json()) as Me;
  const patientHeaders = { "x-kiro-csrf": me.csrf_token };
  const caregiverHeaders = { "x-kiro-csrf": mei.csrf_token };
  const invite = await patient.request.post("/api/v1/family/invitations", { headers: patientHeaders });
  expect(invite.ok()).toBeTruthy();
  const claim = await caregiver.request.post("/api/v1/family/invitations/accept", {
    headers: caregiverHeaders,
    data: { code: (await invite.json()).code },
  });
  expect(claim.ok()).toBeTruthy();
  const claimed = (await claim.json()) as ApiSchema<"FamilyLinkOut">;
  const path = "/api/v1/family/links/" + claimed.id;
  const confirmed = await patient.request.post(path + "/confirm", {
    headers: patientHeaders,
    data: { expected_version: claimed.version },
  });
  expect(confirmed.ok()).toBeTruthy();
  const link = (await confirmed.json()) as ApiSchema<"FamilyLinkOut">;
  const grants = await patient.request.patch(path + "/grants", {
    headers: patientHeaders,
    data: { grants: { ...link.grants, summaries: true, transcripts: true }, expected_version: link.version },
  });
  expect(grants.ok()).toBeTruthy();
  expect(
    (await caregiver.request.post(path + "/agents", { headers: caregiverHeaders, data: { name } })).ok(),
  ).toBeTruthy();
  return {
    owner,
    name,
    shared: async () =>
      (await (await caregiver.request.get(path + "/shared")).json()) as ApiSchema<"FamilySharedOut">,
    close: async () => {
      try {
        const home = (await (await patient.request.get("/api/v1/family")).json()) as ApiSchema<"FamilyHomeOut">;
        const current = home.links.find((item) => item.id === link.id && item.status === "active");
        if (current) {
          const response = await patient.request.post(path + "/revoke", {
            headers: patientHeaders, data: { expected_version: current.version },
          });
          expect(response.ok()).toBeTruthy();
        }
      } finally {
        await caregiver.close();
      }
    },
  };
}

async function startFamily(page: Page, name: string) {
  await page.getByTestId("family-agent-entry").filter({ hasText: name }).click();
  await page.getByRole("button", { name: "Start text chat", exact: true }).click();
  await expect(page.getByTestId("companion-screen")).toBeVisible();
}

test("a patient returns to the same family chat, shares the reviewed transcript and withdraws access in Settings", async ({ browser }) => {
  const dad = await openAs(browser, ACCOUNTS.tan, { width: 390, height: 844 });
  const page = dad.page;
  await patientReady(page);
  const family = await setupFamily(browser, page);
  const line = "My orchids have a new flower today.";
  try {
    await startFamily(page, family.name);
    await page.getByTestId("companion-input").fill(line);
    await page.getByTestId("companion-send").click();
    await expect(page.locator('[data-testid="companion-turn"][data-role="kiro"]')).toHaveCount(2);
    await page.reload();
    await expect(page.getByText("Your chat with " + family.name + " is still open.")).toBeVisible();
    await startFamily(page, family.name);
    const chat = page.getByTestId("companion-screen");
    await expect(chat.getByText(line, { exact: true })).toBeVisible();
    await chat.getByTestId("companion-end").click();
    const skip = chat.getByRole("button", { name: "Skip this check-in" });
    const reviewHeading = chat.getByRole("heading", { name: "Review before sharing" });
    await expect(skip.or(reviewHeading)).toBeVisible();
    if (await skip.isVisible()) await skip.click();
    await expect(reviewHeading).toBeVisible();
    await chat.getByText("Read the full transcript", { exact: true }).click();
    await expect(chat.getByText(line, { exact: true })).toBeVisible();
    await chat.getByRole("switch", { name: "Share the full transcript" }).click();
    const before = await family.shared();
    expect(before.transcripts).toHaveLength(0);
    expect(before.recaps).toHaveLength(0);
    await chat.getByRole("button", { name: "Share selected" }).click();
    await expect.poll(async () => (await family.shared()).transcripts.length).toBe(1);
    expect((await family.shared()).recaps).toHaveLength(0);
    await page.getByTestId("patient-settings").click();
    await page.getByTestId("family-settings").click();
    const connection = page.getByRole("heading", { name: family.owner, exact: true }).locator("..");
    await connection.getByRole("switch", { name: "Full family companion transcripts" }).click();
    await expect.poll(async () => (await family.shared()).transcripts.length).toBe(0);
  } finally {
    await family.close();
    await dad.ctx.close();
  }
});

test("Call nurse rings the assigned nurse and retires the family chat while its browser end request is pending", async ({
  browser,
}) => {
  const dad = await openAs(browser, ACCOUNTS.tan);
  const ben = await openAs(browser, ACCOUNTS.ben);
  await Promise.all([patientReady(dad.page), nurseReady(ben.page)]);
  const family = await setupFamily(browser, dad.page);
  const page = dad.page;
  let release = () => {};
  const hold = new Promise<void>((resolve) => {
    release = resolve;
  });
  try {
    const [start] = await Promise.all([
      page.waitForResponse((r) => r.request().method() === "POST" && r.url().endsWith("/companion/sessions")),
      startFamily(page, family.name),
    ]);
    const ai = (await start.json()) as ApiSchema<"CompanionSessionDetail">;
    await expect(page.getByTestId("companion-screen").getByText(family.name, { exact: true })).toBeVisible();
    await page.route("**/api/v1/companion/sessions/*/end", async (route) => {
      await hold;
      await route.continue().catch(() => {});
    });
    const [call] = await Promise.all([
      page.waitForResponse(
        (r) => r.request().method() === "POST" && /\/conversations\/[^/]+\/calls$/.test(r.url()),
        { timeout: 5000 },
      ),
      page.getByTestId("companion-call-nurse").click(),
    ]);
    expect(call.ok()).toBeTruthy();
    await expect(page.getByTestId("companion-screen")).toHaveCount(0);
    const human = page.getByTestId("call-screen");
    await expect(human.getByRole("heading", { name: "Nurse Ben" })).toBeVisible();
    await expect(human).toHaveAttribute("data-call-state", "ringing");
    await expect(ben.page.getByTestId("incoming-call").getByTestId("incoming-caller")).toHaveText("Mr Tan");
    const ended = await page.request.get("/api/v1/companion/sessions/" + ai.session.id);
    expect(ended.ok()).toBeTruthy();
    expect(((await ended.json()) as ApiSchema<"CompanionSessionDetail">).session.status).toBe("ended");
    await human.getByTestId("cancel-call").click();
    await expect(ben.page.getByTestId("incoming-call")).toBeHidden();
  } finally {
    release();
    await page.unrouteAll({ behavior: "wait" });
    await family.close();
    await ben.ctx.close();
    await dad.ctx.close();
  }
});

test("on a Mandarin phone the patient can read the invitation code from Settings if copying fails", async ({
  browser,
}) => {
  const parent = await openAs(browser, ACCOUNTS.lim, { width: 320, height: 568 });
  const page = parent.page;
  let inviteId: string | undefined;
  try {
    await patientReady(page);
    await parent.ctx.addInitScript(() => {
      Object.defineProperty(navigator, "clipboard", {
        configurable: true,
        value: { writeText: () => Promise.reject(new Error("unavailable")) },
      });
    });
    await page.reload();
    await patientReady(page);
    await expect(page.getByTestId("call-nurse")).toBeVisible();
    await page.getByTestId("patient-settings").click();
    await page.getByTestId("family-settings").click();
    const dialog = page.getByRole("dialog");
    const inviteButton = dialog.getByRole("button", { name: /生成邀请码|Create invitation code/ });
    const [response] = await Promise.all([
      page.waitForResponse((r) => r.request().method() === "POST" && r.url().endsWith("/family/invitations")),
      inviteButton.click(),
    ]);
    const invite = (await response.json()) as ApiSchema<"FamilyInvitationCode">;
    inviteId = invite.id;
    await expect(dialog.getByTestId("family-invitation-code")).toHaveText(invite.code);
    await dialog.getByRole("button", { name: /复制邀请码|Copy code/ }).click();
    await expect(dialog.getByText(/请手动复制上方的邀请码|Copy the code shown above/)).toBeVisible();
    await expect(dialog.getByTestId("family-invitation-code")).toHaveText(invite.code);
  } finally {
    if (inviteId) {
      const me = (await (await page.request.get("/api/v1/me")).json()) as Me;
      await page.request.delete("/api/v1/family/invitations/" + inviteId, {
        headers: { "x-kiro-csrf": me.csrf_token },
      });
    }
    await parent.ctx.close();
  }
});
