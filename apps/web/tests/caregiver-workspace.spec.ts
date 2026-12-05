import { expect, test } from "@playwright/test";
import type { FamilyLink, FamilyAgent } from "../lib/family";
import { ACCOUNTS } from "./helpers";

import { signIn, requestLink, confirmLink } from "./family-fixtures";

test("caregiver home switches patients and clears a delayed shared-care response", async ({
  browser,
}, testInfo) => {
  const caregiver = await browser.newContext({ viewport: { width: 1440, height: 920 } });
  const tan = await browser.newContext();
  const lin = await browser.newContext();
  const page = await caregiver.newPage();
  const owner = await signIn(caregiver.request, `care.ui.${Date.now()}@demo.kiro`, true);
  const sessionTan = await signIn(tan.request, ACCOUNTS.tan);
  const sessionLin = await signIn(lin.request, ACCOUNTS.lin);
  const links: FamilyLink[] = [];
  try {
    const first = await confirmLink(sessionTan, await requestLink(owner, sessionTan));
    links.push(first);
    const secondPending = await requestLink(owner, sessionLin);
    links.push(secondPending);
    await page.goto(`/caregiver#member=${secondPending.id}`);
    await expect(page.getByRole("heading", { name: "Waiting for confirmation" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Shared care" })).toHaveCount(0);
    const second = await confirmLink(sessionLin, secondPending);
    links[1] = second;
    await expect(page.getByRole("heading", { level: 1, name: second.patient_name })).toBeVisible();
    const visitAccess = (await (
      await sessionTan("PATCH", `family/links/${first.id}/grants`, {
        expected_version: first.version,
        grants: { ...first.grants, appointments: true },
      })
    ).json()) as FamilyLink;
    links[0] = visitAccess;
    const agent: FamilyAgent = await (
      await owner("POST", `family/links/${first.id}/agents`, { name: "Garden voice" })
    ).json();
    const path = `family/agents/${agent.id}/voice`;
    const caps = await (await owner("GET", "family/voice-capabilities")).json();
    const canUseSample = caps.mode === "fixture";
    if (canUseSample) {
      await owner("POST", path + "/enroll", {
        consent: true,
        use_fixture: true,
        expected_version: agent.version,
      });
    }
    const switchTo = (name: string) =>
      page
        .getByRole("navigation")
        .getByRole("button", { name: new RegExp(name) })
        .click();
    await switchTo(first.patient_name);
    await expect(page.getByRole("heading", { level: 1, name: first.patient_name })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Upcoming appointments" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Garden voice" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Delete voice", exact: true })).toHaveCount(0);
    if (canUseSample) {
      const voice = page.getByRole("switch", { name: /Enable sample voice/ });
      await expect(voice).toBeDisabled();
      await page.getByRole("button", { name: "Listen to preview" }).click();
      await expect(voice).toBeEnabled({ timeout: 20_000 });
      await voice.click();
      await expect(voice).toBeChecked();
      await voice.click();
      await expect(voice).not.toBeChecked();
      await page.reload();
      await expect(page.getByRole("heading", { level: 1, name: first.patient_name })).toBeVisible();
      await expect(voice).toBeEnabled();
      await voice.click();
      await expect(voice).toBeChecked();
    }

    // Prepare an old, once-authorized response and release it only after a patient switch.
    await switchTo(second.patient_name);
    await expect(page.getByText(/hasn’t shared care information/)).toBeVisible();
    let deliver!: () => void;
    const hold = new Promise<void>((resolve) => {
      deliver = resolve;
    });
    let markQueued!: () => void;
    const queued = new Promise<void>((resolve) => {
      markQueued = resolve;
    });
    await page.route(`**/family/links/${first.id}/shared`, async (route) => {
      const response = await route.fetch();
      markQueued();
      await hold;
      await route.fulfill({ response });
    });
    await switchTo(first.patient_name);
    await queued;
    await switchTo(second.patient_name);
    await expect(page.getByRole("heading", { level: 1, name: second.patient_name })).toBeVisible();
    deliver();
    await expect(page.getByText(/hasn’t shared care information/)).toBeVisible();
    await expect(page.getByRole("heading", { name: "Upcoming appointments" })).toHaveCount(0);
    await expect(page.getByRole("heading", { name: "Garden voice" })).toHaveCount(0);

    await page.setViewportSize({ width: 375, height: 812 });
    await page.getByRole("button", { name: "Choose a family member" }).click();
    await page.getByRole("menuitem", { name: first.patient_name }).click();
    await expect(page.getByRole("heading", { name: "Garden voice" })).toBeVisible();
    const access = page.getByRole("button", { name: "View access" });
    await access.click();
    const matrix = page.getByRole("dialog");
    await expect(matrix.getByText("Allowed", { exact: true })).toHaveCount(1);
    await expect(matrix.getByText("Off", { exact: true })).toHaveCount(4);
    await page.keyboard.press("Escape");
    await expect(access).toBeFocused();
    await page.getByRole("button", { name: "Companion settings" }).click();
    await expect(
      page.getByRole("dialog").getByRole("button", { name: "Delete companion", exact: true }),
    ).toBeVisible();
    await page.keyboard.press("Escape");
    await page.getByRole("button", { name: "Account" }).click();
    await page.getByRole("menuitem", { name: "中文" }).click();
    await expect(page.getByRole("heading", { name: "即将到来的预约" })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
    await page.screenshot({
      path: testInfo.outputPath("caregiver-family-mobile.png"),
      animations: "disabled",
    });
    const reads: string[] = [];
    page.on("request", (request) => {
      if (request.url().endsWith("/shared")) reads.push(request.url());
    });
    await page.goto("/caregiver#member=00000000-0000-0000-0000-000000000000");
    await expect(page.getByRole("heading", { name: /Choose a family member|选择家人/ })).toBeVisible();
    await expect(page).toHaveURL(/\/caregiver$/);
    expect(reads.some((url) => url.includes("00000000-0000-0000-0000-000000000000"))).toBe(false);
  } finally {
    for (const [i, link] of links.entries()) {
      const patient = i === 0 ? sessionTan : sessionLin;
      await patient("POST", `family/links/${link.id}/revoke`, { expected_version: link.version });
    }
    await Promise.all([caregiver.close(), lin.close(), tan.close()]);
  }
});

test("reading a released transcript survives a real heartbeat and stops when offline", async ({
  browser,
}) => {
  const caregiver = await browser.newContext();
  const family = await browser.newContext();
  const page = await caregiver.newPage();
  const owner = await signIn(caregiver.request, `care.read.${Date.now()}@demo.kiro`, true);
  const patient = await signIn(family.request, ACCOUNTS.lim);
  let link = await confirmLink(patient, await requestLink(owner, patient));
  const linkPath = "family/links/" + link.id;
  try {
    link = await (
      await patient("PATCH", linkPath + "/grants", {
        grants: { ...link.grants, transcripts: true },
        expected_version: link.version,
      })
    ).json();
    const agent: FamilyAgent = await (
      await owner("POST", linkPath + "/agents", { name: "Reading companion" })
    ).json();
    const conversation = await (
      await patient("POST", "companion/sessions", {
        mode: "text",
        family_agent_id: agent.id,
        acknowledge_ai: true,
        expected_agent_version: agent.version,
        expected_link_version: link.version,
      })
    ).json();
    const sid = conversation.session.id;
    const words = "I took my umbrella on my walk this morning.";
    await patient("POST", `companion/sessions/${sid}/messages`, { text: words });
    await patient("POST", `companion/sessions/${sid}/end`, {});
    const review = await (await patient("GET", `family/sessions/${sid}/review`)).json();
    await patient("POST", `family/sessions/${sid}/share`, {
      review_token: review.review_token,
      share_transcript: true,
      share_recap: false,
    });

    const familySocket = page.waitForEvent("websocket", {
      predicate: (ws) => ws.url().includes("/family/events?"),
    });
    await page.goto(`/caregiver#member=${link.id}`);
    const socket = await familySocket;
    const summary = page.locator("[data-testid=family-shared-care] summary").first();
    await summary.click();
    await expect(page.getByText(words, { exact: true })).toBeVisible();
    await summary.focus();
    await Promise.all([
      socket.waitForEvent("framereceived", {
        predicate: (frame) => JSON.parse(String(frame.payload)).type === "refresh",
        timeout: 35000,
      }),
      page.waitForResponse((response) => response.url().endsWith(linkPath + "/shared") && response.ok()),
    ]);
    await expect(summary).toBeFocused();
    await expect(page.getByText(words, { exact: true })).toBeVisible();

    await caregiver.setOffline(true);
    await expect(page.getByText(/Connection lost/)).toBeVisible();
    await expect(page.getByText(words, { exact: true })).toHaveCount(0);
    link = await (
      await patient("PATCH", linkPath + "/grants", {
        grants: { ...link.grants, transcripts: false },
        expected_version: link.version,
      })
    ).json();
    await caregiver.setOffline(false);
    await expect(page.getByText(/hasn’t shared care information/)).toBeVisible();
    await expect(page.getByRole("heading", { name: "Shared transcripts" })).toHaveCount(0);
  } finally {
    await caregiver.setOffline(false);
    await patient("POST", linkPath + "/revoke", { expected_version: link.version });
    await Promise.all([caregiver.close(), family.close()]);
  }
});

test("switching caregiver accounts in another tab clears the old family while a separate browser stays signed in", async ({
  browser,
}) => {
  const original = await browser.newContext();
  const independent = await browser.newContext();
  const other = await browser.newContext();
  const tan = await browser.newContext();
  const lin = await browser.newContext();
  const firstEmail = `care.tabs.first.${Date.now()}@demo.kiro`;
  const secondEmail = `care.tabs.second.${Date.now()}@demo.kiro`;
  const firstOwner = await signIn(original.request, firstEmail, true);
  const secondOwner = await signIn(other.request, secondEmail, true);
  const sessionTan = await signIn(tan.request, ACCOUNTS.tan);
  const sessionLin = await signIn(lin.request, ACCOUNTS.lin);
  const first = await confirmLink(sessionTan, await requestLink(firstOwner, sessionTan));
  const second = await confirmLink(sessionLin, await requestLink(secondOwner, sessionLin));
  try {
    await firstOwner("POST", `family/links/${first.id}/agents`, { name: "First family's companion" });
    await secondOwner("POST", `family/links/${second.id}/agents`, { name: "Second family's companion" });
    await signIn(independent.request, firstEmail);
    const independentPage = await independent.newPage();
    const firstTab = await original.newPage();
    await Promise.all([independentPage.goto("/caregiver"), firstTab.goto("/caregiver")]);
    await expect(firstTab.getByRole("heading", { name: "First family's companion" })).toBeVisible();
    await expect(independentPage.getByRole("heading", { name: "First family's companion" })).toBeVisible();

    const secondTab = await original.newPage();
    await secondTab.goto("/login");
    await secondTab.getByLabel("Email", { exact: true }).fill(secondEmail);
    await secondTab.getByLabel("Password", { exact: true }).fill("kiro-demo");
    await secondTab.getByRole("button", { name: "Sign in", exact: true }).click();
    for (const page of [firstTab, secondTab]) {
      await expect(page.getByRole("heading", { name: "Second family's companion" })).toBeVisible();
      await expect(page.getByRole("heading", { level: 1, name: second.patient_name })).toBeVisible();
      await expect(page.getByText(first.patient_name, { exact: true })).toHaveCount(0);
      await expect(page.getByText("First family's companion", { exact: true })).toHaveCount(0);
    }
    await independentPage.reload();
    await expect(independentPage.getByRole("heading", { name: "First family's companion" })).toBeVisible();
    await expect(independentPage.getByRole("heading", { level: 1, name: first.patient_name })).toBeVisible();
    await expect(independentPage.getByText("Second family's companion", { exact: true })).toHaveCount(0);

    // A dropped logout request must not tell a family using a shared computer that it signed out.
    await secondTab.route("**/auth/logout", (route) => route.abort("internetdisconnected"));
    const account = secondTab.getByRole("button", { name: /account$/i }).last();
    await account.click();
    await secondTab.getByRole("menuitem", { name: "Sign out" }).click();
    await expect(secondTab.getByText("You’re still signed in")).toBeVisible();
    await expect(secondTab).toHaveURL(/\/caregiver/);
    await secondTab.unroute("**/auth/logout");
    await account.click();
    await secondTab.getByRole("menuitem", { name: "Sign out" }).click();
    await expect(secondTab).toHaveURL(/\/login$/);
    await expect(firstTab).toHaveURL(/\/login$/);
    await expect(independentPage.getByRole("heading", { name: "First family's companion" })).toBeVisible();
  } finally {
    await sessionTan("POST", `family/links/${first.id}/revoke`, { expected_version: first.version });
    await sessionLin("POST", `family/links/${second.id}/revoke`, { expected_version: second.version });
    await Promise.all([original.close(), independent.close(), other.close(), tan.close(), lin.close()]);
  }
});
