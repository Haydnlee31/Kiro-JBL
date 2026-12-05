import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import type { FamilyHome, FamilyInvite } from "../lib/family";
import { ACCOUNTS } from "./helpers";
import { confirmLink, requestLink, signIn } from "./family-fixtures";

test("anonymous signup and invitation fit a 320px phone in both languages", async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 320, height: 740 } });
  try {
    const page = await context.newPage();
    let familyRequests = 0;
    page.on("request", (request) => {
      if (request.url().includes("/api/v1/family")) familyRequests++;
    });
    for (const path of ["/caregiver/signup", "/caregiver/invite#AAAAAAAAAAAAAAAAAAAAAAAA"]) {
      await page.goto(path);
      for (const zh of [false, true]) {
        if (zh) await page.getByRole("button", { name: "中文", exact: true }).click();
        await expect(page.getByLabel(zh ? "您的姓名" : "Your name", { exact: true })).toBeVisible();
        const submit = page.locator("form button[type=submit]");
        await expect(submit).toBeVisible();
        expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320);
        const box = await submit.boundingBox();
        expect(box && box.x >= 0 && box.x + box.width <= 320 && box.height >= 44).toBe(true);
      }
    }
    expect(familyRequests).toBe(0);
  } finally {
    await context.close();
  }
});

for (const role of ["patient", "staff"] as const) {
  test(`an invitation opened as ${role} stays unclaimed until the caregiver requests it`, async ({
    browser, browserName,
  }, testInfo) => {
    const viewer = await browser.newContext({ viewport: { width: 320, height: 740 } });
    const recipient = await browser.newContext();
    const invitingPatient = await browser.newContext();
    const previousPatient = await browser.newContext();
    const existingEmail = `care.invite.${role}.${Date.now()}@demo.kiro`;
    const owner = await signIn(recipient.request, existingEmail, true);
    const previous = await signIn(previousPatient.request, ACCOUNTS.tan);
    const linked = await confirmLink(previous, await requestLink(owner, previous));
    const inviter = await signIn(invitingPatient.request, ACCOUNTS.lim);
    const invite: FamilyInvite = await (await inviter("POST", "family/invitations", {})).json();
    await signIn(viewer.request, role === "patient" ? ACCOUNTS.lin : ACCOUNTS.aisha);
    try {
      const page = await viewer.newPage();
      let exposedCode = false;
      let claims = 0;
      let familyRequests = 0;
      page.on("request", (request) => {
        if (request.url().includes(invite.code) || request.headers().referer?.includes(invite.code))
          exposedCode = true;
        if (request.url().includes("/api/v1/family")) familyRequests++;
        if (request.url().endsWith("/family/invitations/accept")) claims++;
      });
      await page.goto("/caregiver/invite#" + invite.code);
      const change = page.getByRole("button", { name: /Use a caregiver account|使用家属账号/ });
      await expect(change).toBeVisible();
      await expect(page.getByRole("textbox")).toHaveCount(0);
      await expect(page.getByText(/Mr Lim/)).toHaveCount(0);
      expect(familyRequests).toBe(0);
      const invitationHome: FamilyHome = await (await inviter("GET", "family")).json();
      expect(invitationHome.invitations.some((item) => item.id === invite.id)).toBe(true);

      const language = page.getByRole("button", { name: /^(中文|English)$/ });
      await language.focus();
      const wasChinese = (await language.innerText()) === "English";
      await page.keyboard.press("Enter");
      await expect(page.locator("main")).toHaveAttribute("lang", wasChinese ? "en" : "zh");
      // macOS WebKit uses Option-Tab to traverse all controls under its default keyboard setting.
      await page.keyboard.press(browserName === "webkit" && process.platform === "darwin" ? "Alt+Tab" : "Tab");
      await expect(change).toBeFocused();
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320);
      const audit = await new AxeBuilder({ page })
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
        .analyze();
      expect(audit.violations.map((v) => v.id)).toEqual([]);
      await page.screenshot({
        path: testInfo.outputPath("invitation-320-" + role + ".png"),
        animations: "disabled",
      });

      if (role === "patient") {
        await page.keyboard.press("Enter");
        await expect(page.getByLabel(/^(Email|电子邮箱)$/)).toBeVisible();
        await page.getByLabel(/^(Email|电子邮箱)$/).fill(existingEmail);
        await page.getByLabel(/^(Password|密码)$/).fill("kiro-demo");
        const submit = page.getByRole("button", { name: /Sign in and request connection|登录并请求关联/ });
        await submit.focus();
        await expect(submit).toBeFocused();
        expect(claims).toBe(0);
        await page.keyboard.press("Enter");
      } else {
        // Changing the cookie in another tab replaces the role display. Visiting still did not consume the invitation.
        const otherTab = await viewer.newPage();
        await otherTab.goto("/login");
        await otherTab.getByLabel("Email", { exact: true }).fill(existingEmail);
        await otherTab.getByLabel("Password", { exact: true }).fill("kiro-demo");
        await otherTab.getByRole("button", { name: "Sign in", exact: true }).click();
        await expect(otherTab).toHaveURL(/\/caregiver/);
        await page.bringToFront();
        const request = page.getByRole("button", { name: /^(Request connection|请求关联)$/ });
        await expect(request).toBeVisible();
        await expect(change).toHaveCount(0);
        expect(claims).toBe(0);
        await request.click();
      }
      await expect(page).toHaveURL(/\/caregiver#member=[a-f0-9-]{36}$/);
      await expect(
        page.getByRole("heading", { name: /Waiting for confirmation|等待家人确认/ }),
      ).toBeVisible();
      await expect(page.getByRole("heading", { name: /Shared care|家人分享/ })).toHaveCount(0);
      await expect(page.getByText(/Mr Lim/)).toHaveCount(0);
      const after: FamilyHome = await (await owner("GET", "family")).json();
      const pending = after.links.find((item) => item.status === "pending");
      expect(pending?.id).toBe(new URL(page.url()).hash.slice("#member=".length));
      expect(pending?.id).not.toBe(linked.id);
      expect(claims).toBe(1);
      expect(exposedCode).toBe(false);
    } finally {
      const home: FamilyHome = await (await owner("GET", "family")).json();
      const pending = home.links.find((item) => item.status === "pending");
      if (pending) {
        await inviter("POST", `family/links/${pending.id}/revoke`, { expected_version: pending.version });
      } else {
        await inviter("DELETE", "family/invitations/" + invite.id);
      }
      await previous("POST", `family/links/${linked.id}/revoke`, { expected_version: linked.version });
      await Promise.all([
        viewer.close(),
        recipient.close(),
        invitingPatient.close(),
        previousPatient.close(),
      ]);
    }
  });
}

test("malformed and cancelled invitations give no family access", async ({ browser }) => {
  const viewer = await browser.newContext({ viewport: { width: 320, height: 740 } });
  const invitingPatient = await browser.newContext();
  try {
    const owner = await signIn(viewer.request, `care.invite.expired.${Date.now()}@demo.kiro`, true);
    const inviter = await signIn(invitingPatient.request, ACCOUNTS.lim);
    const cancelled: FamilyInvite = await (await inviter("POST", "family/invitations", {})).json();
    await inviter("DELETE", "family/invitations/" + cancelled.id);
    const page = await viewer.newPage();
    let claims = 0;
    page.on("request", (request) => {
      if (request.url().endsWith("/family/invitations/accept")) claims++;
    });
    await page.goto("/caregiver/invite#invalid");
    const unavailable = page.getByText(
      "This invitation is unavailable. Ask your family member for a fresh link.",
    );
    await expect(unavailable).toBeVisible();
    await expect(page.getByRole("link", { name: "Open Kiro" })).toHaveAttribute("href", "/caregiver");
    await expect(page.getByRole("button", { name: "Request connection" })).toHaveCount(0);
    await page.goto("/caregiver/invite#" + cancelled.code);
    const request = page.getByRole("button", { name: "Request connection" });
    await expect(request).toBeVisible();
    expect(claims).toBe(0);
    await request.click();
    await expect(unavailable).toBeVisible();
    await expect(request).toHaveCount(0);
    const home: FamilyHome = await (await owner("GET", "family")).json();
    expect(home.links).toHaveLength(0);
    expect(claims).toBe(1);
    await page.getByRole("button", { name: "中文" }).click();
    await expect(page.getByRole("status")).toContainText("这份邀请已无法使用");
    await expect(page.getByText(/Mr Lim/)).toHaveCount(0);
  } finally {
    await Promise.all([viewer.close(), invitingPatient.close()]);
  }
});
