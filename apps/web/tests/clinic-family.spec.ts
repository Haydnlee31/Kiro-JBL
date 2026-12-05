import type { APIRequestContext, Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import type { ApiSchema, CompanionSessionDetail, Conversation, Me } from "@kiro/contracts";
import { ACCOUNTS, nurseReady, openAs, patientReady } from "./helpers";

async function post<T>(http: APIRequestContext, path: string, csrf: string, data: unknown = {}): Promise<T> {
  const response = await http.post("/api/v1/" + path, { data, headers: { "x-kiro-csrf": csrf } });
  expect(response.ok(), `${path} returned ${response.status()}`).toBeTruthy();
  return response.json();
}

async function holdPatientContext(page: Page, patientId: string) {
  const path = `/api/v1/patients/${patientId}/context`;
  let release!: () => void;
  let received!: () => void;
  const held = new Promise<void>((resolve) => { release = resolve; });
  const captured = new Promise<void>((resolve) => { received = resolve; });
  await page.route(`**${path}`, async (route) => {
    const response = await route.fetch();
    received();
    await held;
    await route.fulfill({ response });
  }, { times: 1 });
  return {
    captured,
    async deliver() {
      const lateResponse = page.waitForResponse((r) => r.url().endsWith(path));
      release();
      await (await lateResponse).finished();
      await page.evaluate(() => new Promise<void>((done) => requestAnimationFrame(() => requestAnimationFrame(() => done()))));
    },
  };
}

test("an offline nurse sees the family alert on sign-in and the doctor’s chart stays on the selected patient", async ({ browser }) => {
  const owner = await browser.newContext();
  const caregiver = await browser.newContext();
  const stamp = Date.now().toString(36);
  const name = `Lynn ${stamp}`;
  const phrase = `I fell and hit my head beside the green bench ${stamp}.`;
  const patient = await post<{ csrf_token: string }>(owner.request, "auth/login", "", { email: ACCOUNTS.lin, password: "kiro-demo" });
  const me = await post<{ csrf_token: string }>(caregiver.request, "auth/caregiver/signup", "", {
    display_name: name, email: `lynn.${stamp}@demo.kiro`, password: "demo-family-2026",
  });
  const persons = await (await owner.request.get("/api/v1/conversations")).json() as Conversation[];
  const patientId = persons[0].patient_id;
  const invite = await post<ApiSchema<"FamilyInvitationCode">>(owner.request, "family/invitations", patient.csrf_token);
  const pending = await post<ApiSchema<"FamilyLinkOut">>(caregiver.request, "family/invitations/accept", me.csrf_token, { code: invite.code });
  const link = await post<ApiSchema<"FamilyLinkOut">>(owner.request, `family/links/${pending.id}/confirm`, patient.csrf_token, { expected_version: pending.version });
  const agent = await post<ApiSchema<"FamilyAgentOut">>(caregiver.request, `family/links/${link.id}/agents`, me.csrf_token, { name: "Garden companion" });
  const session = await post<CompanionSessionDetail>(owner.request, "companion/sessions", patient.csrf_token, {
    mode: "text", family_agent_id: agent.id, acknowledge_ai: true,
    expected_agent_version: agent.version, expected_link_version: link.version,
  });
  const sessionPath = `companion/sessions/${session.session.id}`;
  await post(owner.request, sessionPath + "/messages", patient.csrf_token, { text: phrase });
  await post(owner.request, sessionPath + "/end", patient.csrf_token);

  const nurse = await openAs(browser, ACCOUNTS.aisha);
  const doctor = await openAs(browser, "doctor.chen@demo.kiro");
  try {
    await nurseReady(nurse.page);
    const banner = nurse.page.getByTestId("urgent-alert-banner");
    await expect(banner).toContainText("Mdm Lin");
    await banner.getByRole("button", { name: "Review" }).click();
    const alert = nurse.page.getByTestId("alert-row").filter({ hasText: phrase });
    await expect(alert).toHaveAttribute("data-severity", "urgent");
    const sessions = nurse.page.getByRole("region", { name: "Companion conversations" });
    await sessions.getByRole("button", { name: /text.*Escalated/ }).first().click();
    await expect(sessions.getByText(phrase, { exact: true })).toBeVisible();
    await alert.getByTestId("resolve-alert").click();

    await nurseReady(doctor.page);
    const chart = doctor.page.getByTestId("patient-context");
    const familyFromChart = async () => {
      const snapshot = await doctor.ctx.request.get(`/api/v1/patients/${patientId}/context`);
      expect(snapshot.ok()).toBe(true);
      return (await snapshot.json() as ApiSchema<"PatientContextOut">).family_caregivers.find((entry) => entry.display_name === name);
    };
    await doctor.page.getByTestId("conv-mdm-lin").click();
    await doctor.page.getByRole("tab", { name: "Patient", exact: true }).click();
    await expect(chart.getByText("Mdm Lin", { exact: true })).toBeVisible();
    await expect(chart.getByRole("heading", { name: "Appointments" })).toBeVisible();
    await expect(chart.getByRole("region", { name: "Family sharing" })).toHaveCount(0);
    expect((await familyFromChart())?.grants).toEqual(link.grants);
    await doctor.page.setViewportSize({ width: 390, height: 844 });
    const openPanel = doctor.page.getByTestId("open-kiro");
    await openPanel.focus();
    await doctor.page.keyboard.press("Enter");
    const sheet = doctor.page.getByRole("dialog", { name: "Kiro" });
    await expect(sheet.getByRole("tab", { name: "Patient", exact: true })).toHaveAttribute("aria-selected", "true");
    await expect(sheet.getByText("Mdm Lin", { exact: true })).toBeVisible();
    await sheet.evaluate(async (dialog) => {
      await document.fonts.ready;
      await new Promise<void>((done) => requestAnimationFrame(() => done()));
      const entering = dialog.parentElement!.getAnimations({ subtree: true })
        .filter((animation) => Number.isFinite(animation.effect?.getComputedTiming().endTime));
      await Promise.allSettled(entering.map((animation) => animation.finished));
    });
    const audit = await new AxeBuilder({ page: doctor.page }).include('[role="dialog"][aria-label="Kiro"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
    expect(audit.violations.filter((v) => v.impact === "critical" || v.impact === "serious").map((v) => v.id)).toEqual([]);
    await doctor.page.keyboard.press("Escape");
    await expect(sheet).toHaveCount(0);
    await doctor.page.setViewportSize({ width: 1440, height: 900 });
    await doctor.page.getByTestId("conv-mr-tan").click();
    await expect(chart.getByText("Mr Tan", { exact: true })).toBeVisible();

    // Return Lin's older response after the doctor has already opened Mr Tan's chart.
    const switching = await holdPatientContext(doctor.page, patientId);
    await doctor.page.getByTestId("conv-mdm-lin").click();
    await switching.captured;
    await doctor.page.getByTestId("conv-mr-tan").click();
    await expect(chart.getByText("Mr Tan", { exact: true })).toBeVisible();
    await switching.deliver();
    await expect(chart.getByText("Mr Tan", { exact: true })).toBeVisible();
    await expect(chart.getByText(name, { exact: true })).toHaveCount(0);

    const updated = await owner.request.patch(`/api/v1/family/links/${link.id}/grants`, {
      data: { expected_version: link.version, grants: { ...link.grants, appointments: true } },
      headers: { "x-kiro-csrf": patient.csrf_token },
    });
    expect(updated.ok()).toBeTruthy();
    expect((await familyFromChart())?.grants.appointments).toBe(true);
    await post(caregiver.request, `family/links/${link.id}/revoke`, me.csrf_token, { expected_version: (await updated.json()).version });
    expect(await familyFromChart()).toBeUndefined();
    await expect(chart.getByText("Mr Tan", { exact: true })).toBeVisible();
  } finally {
    await Promise.all([nurse.ctx.close(), doctor.ctx.close(), owner.close(), caregiver.close()]);
  }
});

test("a family chat reaches the assigned nurse and only the accepted booking appears for the caregiver", async ({ browser }) => {
  test.setTimeout(180_000);
  const patient = await openAs(browser, ACCOUNTS.lim, { width: 390, height: 844 });
  const nurse = await openAs(browser, ACCOUNTS.aisha);
  const caregiver = await browser.newContext();
  const otherStaff = await browser.newContext();
  try {
    await Promise.all([patientReady(patient.page), nurseReady(nurse.page)]);
    const owner = await (await patient.ctx.request.get("/api/v1/me")).json() as Me;
    const staff = await (await nurse.ctx.request.get("/api/v1/me")).json() as Me;
    await post(otherStaff.request, "auth/login", "", { email: ACCOUNTS.ben, password: "kiro-demo" });
    const email = `family.booking.${crypto.randomUUID()}@demo.kiro`;
    const account = await post<Me>(caregiver.request, "auth/caregiver/signup", "", { display_name: "Iris", email, password: "demo-family-2026" });
    const invitation = await post<ApiSchema<"FamilyInvitationCode">>(patient.ctx.request, "family/invitations", owner.csrf_token);
    const pending = await post<ApiSchema<"FamilyLinkOut">>(caregiver.request, "family/invitations/accept", account.csrf_token, { code: invitation.code });
    const path = `family/links/${pending.id}`;
    const active = await post<ApiSchema<"FamilyLinkOut">>(patient.ctx.request, path + "/confirm", owner.csrf_token, { expected_version: pending.version });
    const grants = await patient.ctx.request.patch("/api/v1/" + path + "/grants", {
      data: { expected_version: active.version, grants: { ...active.grants, appointments: true } },
      headers: { "x-kiro-csrf": owner.csrf_token },
    });
    expect(grants.ok()).toBe(true);
    const current = await grants.json() as ApiSchema<"FamilyLinkOut">;
    const agentName = "Iris’s companion " + crypto.randomUUID().slice(0, 8);
    await post(caregiver.request, path + "/agents", account.csrf_token, { name: agentName });
    const page = await caregiver.newPage();
    const openingSocket = page.waitForEvent("websocket", (socket) => new URL(socket.url()).pathname.endsWith("/family/events"));
    await page.goto("/caregiver");
    const socket = await openingSocket;
    const sharedPath = "/api/v1/" + path + "/shared";
    const snapshot = async () => (await (await caregiver.request.get(sharedPath)).json()) as ApiSchema<"FamilySharedOut">;
    const initial = await snapshot();
    expect(initial).toMatchObject({ recaps: [], transcripts: [], instructions: [], checkins: [] });
    await expect(page.getByText("Nothing shared yet.").or(page.getByRole("heading", { name: "Upcoming appointments" }))).toBeVisible();
    await page.evaluate(() => { document.documentElement.dataset.bookingReview = "mounted"; });

    const conversations = await (await patient.ctx.request.get("/api/v1/conversations")).json() as Conversation[];
    const { id: conversationId, patient_id: patientId } = conversations[0];
    const suggestions = `conversations/${conversationId}/suggestions`;
    // The detector intentionally suppresses matching requests completed in the last 24 hours.
    const recent = await (await nurse.ctx.request.get("/api/v1/" + suggestions)).json() as ApiSchema<"SuggestionOut">[];
    const times = Array.from({ length: 60 }, (_, minute) => "09:" + String(minute).padStart(2, "0"));
    const time = times.find((candidate) => !recent.some((s) => s.preference.time === candidate))!;
    const request = `Please book a new appointment on Friday around ${time} am before my pottery class.`;
    for (const person of [caregiver.request, patient.ctx.request, otherStaff.request]) {
      expect((await person.get("/api/v1/" + suggestions)).status()).toBe(404);
    }
    await nurse.page.getByTestId("conv-mr-lim").click();
    await patient.page.getByTestId("family-agent-entry").filter({ hasText: agentName }).click();
    const starting = patient.page.waitForResponse((r) => r.url().endsWith("/companion/sessions") && r.request().method() === "POST");
    await patient.page.getByRole("button", { name: /^(Start text chat|开始文字聊天)$/ }).click();
    const chat = await (await starting).json() as CompanionSessionDetail;
    await patient.page.getByTestId("companion-input").fill(request);
    await patient.page.getByTestId("companion-send").click();
    await expect(patient.page.locator('[data-testid="companion-turn"][data-role="kiro"]')).toHaveCount(2);
    await patient.page.getByTestId("companion-end").click();
    const skipCheckin = patient.page.getByRole("button", { name: /^(Skip this check-in|跳过此记录)$/ });
    const done = patient.page.getByRole("button", { name: /^(Done|完成)$/ });
    await expect(skipCheckin.or(done)).toBeVisible();
    if (await skipCheckin.isVisible()) await skipCheckin.click();
    await done.click();

    const proposal = nurse.page.locator('[data-testid="suggestion-card"][data-status="pending"]').filter({ hasText: request });
    await expect(proposal).toBeVisible();
    await expect(proposal.locator("figcaption")).toHaveText("Patient to Kiro Companion");
    await expect(proposal.getByTestId("suggestion-slot")).toContainText("Fri");
    await expect(patient.page.locator('[data-testid="offer-card"][data-status="offered"]')).toHaveCount(0);
    expect((await snapshot()).appointments).toEqual(initial.appointments);
    const sent = nurse.page.waitForResponse((r) => r.url().endsWith("/send") && r.request().method() === "POST");
    await proposal.getByTestId("send-suggestion").click();
    const offered = await (await sent).json() as ApiSchema<"SuggestionOut">;
    expect(offered.trigger_source).toBe("family_companion");
    const offer = patient.page.locator('[data-testid="offer-card"][data-status="offered"]');
    await expect(offer.getByTestId("offer-accept")).toBeVisible();
    expect((await snapshot()).appointments).toEqual(initial.appointments);
    expect((await caregiver.request.get(`/api/v1/companion/sessions/${chat.session.id}`)).status()).toBe(404);
    expect((await caregiver.request.get(`/api/v1/conversations/${conversationId}/messages`)).status()).toBe(404);
    expect((await caregiver.request.post(`/api/v1/offers/${offered.id}/respond`, {
      data: { response: "accept", idempotency_key: crypto.randomUUID() }, headers: { "x-kiro-csrf": account.csrf_token },
    })).status()).toBe(404);

    const changed = socket.waitForEvent("framereceived", ({ payload }) => JSON.parse(String(payload)).type === "invalidate");
    const refreshed = page.waitForResponse(async (response) => response.url().endsWith(sharedPath) &&
      response.ok() && (await response.json()).appointments.length === initial.appointments.length + 1);
    await offer.getByTestId("offer-accept").click();
    expect(JSON.parse(String((await changed).payload))).toEqual({ type: "invalidate" });
    const visible = await (await refreshed).json() as ApiSchema<"FamilySharedOut">;
    const added = visible.appointments.filter((a) => !initial.appointments.some((old) => old.id === a.id));
    expect(added).toHaveLength(1);
    const booked = added[0];
    expect(booked).toMatchObject({ status: "booked", starts_at: offered.starts_at });
    expect(visible).toEqual({ ...initial, appointments: expect.arrayContaining([...initial.appointments, booked]) });
    const chart = await (await nurse.ctx.request.get(`/api/v1/patients/${patientId}/context`)).json() as ApiSchema<"PatientContextOut">;
    expect(chart.appointments.find((appointment) => appointment.id === booked.id)).toMatchObject({
      status: "booked", starts_at: booked.starts_at, clinician: booked.clinician, location: booked.location,
    });
    const sharedCare = page.getByTestId("family-shared-care");
    await expect(sharedCare.getByRole("heading", { name: "Upcoming appointments" })).toBeVisible();
    await expect(sharedCare.locator("li").filter({ has: page.locator(`time[datetime="${booked.starts_at}"]`) })).toContainText(booked.location);
    await expect(sharedCare.getByRole("heading")).toHaveCount(1);
    await expect(page.getByText(request)).toHaveCount(0);
    await expect(page.getByTestId("offer-card")).toHaveCount(0);
    await expect(page.locator("html")).toHaveAttribute("data-booking-review", "mounted");
    const audit = await new AxeBuilder({ page }).include('[data-testid="family-shared-care"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
    expect(audit.violations.map((violation) => violation.id)).toEqual([]);

    // Complete a patient-approved cancellation to release this test’s slot.
    const cancel = await post<ApiSchema<"SuggestionOut">>(nurse.ctx.request, suggestions, staff.csrf_token, { tool: "cancel", appointment_id: booked.id });
    await post(nurse.ctx.request, `suggestions/${cancel.id}/send`, staff.csrf_token, { expected_revision: cancel.revision });
    await post(patient.ctx.request, `offers/${cancel.id}/respond`, owner.csrf_token, { response: "accept", idempotency_key: crypto.randomUUID() });
    await expect(page.locator(`time[datetime="${booked.starts_at}"]`)).toHaveCount(0);
    expect(await snapshot()).toEqual(initial);
    await post(patient.ctx.request, path + "/revoke", owner.csrf_token, { expected_version: current.version });
  } finally {
    await Promise.all([patient.ctx.close(), nurse.ctx.close(), caregiver.close(), otherStaff.close()]);
  }
});
