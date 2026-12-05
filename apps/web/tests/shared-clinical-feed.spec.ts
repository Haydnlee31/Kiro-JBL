import { expect, test, type BrowserContext } from "@playwright/test";
import type { ApiSchema, CompanionSessionDetail, Me } from "@kiro/contracts";
import { confirmLink, requestLink, signIn } from "./family-fixtures";
import { ACCOUNTS } from "./helpers";

type Account = Awaited<ReturnType<typeof signIn>>;
type Link = ApiSchema<"FamilyLinkOut">;
type Shared = ApiSchema<"FamilySharedOut">;
type Fact = ApiSchema<"RecordFactOut">;

async function connectFamily(ctx: BrowserContext, patient: Account, grants: Partial<Link["grants"]>) {
  const email = `clinical.${crypto.randomUUID()}@demo.kiro`;
  const read = await signIn(ctx.request, email, true);
  const active = await confirmLink(patient, await requestLink(read, patient));
  const path = `family/links/${active.id}`;
  const link: Link = await (await patient("PATCH", path + "/grants", {
    grants: { ...active.grants, ...grants }, expected_version: active.version,
  })).json();
  return { ctx, read, link, path, revoke: () => patient("POST", path + "/revoke", { expected_version: link.version }) };
}

async function openDashboard(family: Awaited<ReturnType<typeof connectFamily>>) {
  const page = await family.ctx.newPage();
  const received: string[] = [];
  page.on("websocket", (socket) => {
    if (!new URL(socket.url()).pathname.endsWith("/family/events")) return;
    socket.on("framereceived", ({ payload }) => received.push(String(payload)));
  });
  const invalidations = () => received.filter((frame) => JSON.parse(frame).type === "invalidate").length;
  await page.goto("/caregiver");
  await expect(page.getByRole("heading", { level: 1, name: family.link.patient_name })).toBeVisible();
  await expect.poll(invalidations).toBeGreaterThan(0);
  const snapshot = async (): Promise<Shared> => (await family.read("GET", family.path + "/shared")).json();
  const nextUpdate = (match: (s: Shared) => boolean) =>
    page.waitForResponse(async (r) => r.url().endsWith("/api/v1/" + family.path + "/shared") &&
      r.ok() && match(await r.json()));
  const originalDocument = await page.evaluateHandle(() => document);
  return { page, snapshot, nextUpdate, received, invalidations, originalDocument };
}

test("confirmed check-ins and superseded care instructions reach only their own live caregiver dashboards", async ({ browser, context }) => {
  test.setTimeout(150_000);
  const contexts = await Promise.all(Array.from({ length: 5 }, () => browser.newContext()));
  const [clinicianCtx, otherPatientCtx, checksCtx, instructionsCtx, outsideCtx] = contexts;
  const patient = await signIn(context.request, ACCOUNTS.tan);
  const clinician = await signIn(clinicianCtx.request, "doctor.chen@demo.kiro");
  const otherPatient = await signIn(otherPatientCtx.request, ACCOUNTS.lin);
  const links: Awaited<ReturnType<typeof connectFamily>>[] = [];
  let sessionToEnd: string | undefined;
  let original: Fact | undefined;
  let updated: Fact | undefined;
  try {
    const checks = await connectFamily(checksCtx, patient, { checkins: true });
    links.push(checks);
    const instructions = await connectFamily(instructionsCtx, patient, { instructions: true });
    links.push(instructions);
    const outside = await connectFamily(outsideCtx, otherPatient, { checkins: true, instructions: true });
    links.push(outside);
    const agent: ApiSchema<"FamilyAgentOut"> = await (await checks.read("POST", checks.path + "/agents", { name: "Garden companion" })).json();
    const chat: CompanionSessionDetail = await (await patient("POST", "companion/sessions", {
      mode: "text", family_agent_id: agent.id, acknowledge_ai: true,
      expected_agent_version: agent.version, expected_link_version: checks.link.version,
    })).json();
    sessionToEnd = `companion/sessions/${chat.session.id}/end`;
    const messages = `companion/sessions/${chat.session.id}/messages`;
    const [checkDashboard, instructionDashboard, otherDashboard] = await Promise.all([checks, instructions, outside].map(openDashboard));
    const dashboards = [checkDashboard, instructionDashboard, otherDashboard];
    const baselines = dashboards.map((dashboard) => dashboard.invalidations());
    const [checkBefore, instructionsBefore, otherBefore] = await Promise.all(dashboards.map((dashboard) => dashboard.snapshot()));
    expect(checkBefore).toEqual({ checkins: [], instructions: [], appointments: [], recaps: [], transcripts: [] });
    const me: Me = await (await patient("GET", "me")).json();
    const chart: ApiSchema<"PatientContextOut"> = await (await clinician("GET", `patients/${me.patient_id}/context`)).json();
    original = chart.facts.find((f) => f.status === "active" && f.fact_type === "medication_instruction");
    expect(original).toBeDefined();
    const current = instructionsBefore.instructions.find((f) => f.id === original!.id)!;
    await expect(instructionDashboard.page.getByText(current.text, { exact: true })).toBeVisible();

    // A chat suggestion becomes family-visible only when this patient reviews and confirms it.
    const text = "I slept badly beside the window last night.";
    const reply: ApiSchema<"CompanionTurnResult"> = await (await patient("POST", messages, { text })).json();
    const draft = reply.checkin!;
    expect(draft).toBeTruthy();
    expect((await checkDashboard.snapshot()).checkins).toEqual([]);
    await expect(checkDashboard.page.getByRole("heading", { name: "Confirmed check-ins" })).toHaveCount(0);
    await expect(checkDashboard.page.getByText(text)).toHaveCount(0);
    const visibleCheck = checkDashboard.nextUpdate((shared) => shared.checkins.some((r) => r.local_date === draft.local_date && r.values.sleep === "good"));
    const confirmPath = `checkins/${draft.id}/confirm`;
    let confirmed: ApiSchema<"CheckInOut">;
    if (draft.status === "in_progress") {
      expect(draft.sleep).toBe("poor");
      const patientPage = await context.newPage();
      await patientPage.goto("/patient");
      await patientPage.getByTestId("confirm-checkin-link").click();
      const form = patientPage.getByTestId("checkin-confirm");
      await expect(form).toContainText("Shared with your care team.");
      await form.getByTestId("checkin-sleep-good").click();
      const saving = patientPage.waitForResponse((r) => r.url().endsWith(confirmPath) && r.request().method() === "POST");
      await form.getByTestId("checkin-confirm-button").click();
      confirmed = await (await saving).json();
    } else {
      // A repeat on the same synthetic day can re-confirm through the same patient endpoint.
      confirmed = await (await patient("POST", confirmPath, { expected_version: draft.version, sleep: "good" })).json();
    }
    expect(confirmed.status).toBe("confirmed");
    await visibleCheck;
    const readings = checkDashboard.page.getByTestId("family-shared-care");
    await expect(readings.getByRole("heading", { name: "Confirmed check-ins" })).toBeVisible();
    await expect(readings.locator("dt").filter({ hasText: /^Sleep$/ }).locator("+ dd")).toHaveText("Good");
    await expect(readings.getByRole("heading")).toHaveCount(1);
    await expect(instructionDashboard.page.getByRole("heading", { name: "Confirmed check-ins" })).toHaveCount(0);
    expect((await instructionDashboard.snapshot()).checkins).toEqual([]);
    expect(await otherDashboard.snapshot()).toEqual(otherBefore);
    const reviewed = await checkDashboard.snapshot();
    expect(reviewed.checkins.map((r) => r.values)).toContainEqual(expect.objectContaining({ sleep: "good" }));
    // Exercise a fresh field when rerunning against a partially completed day's check-in.
    const reported = reviewed.checkins.find((r) => r.local_date === draft.local_date)!.values;
    const additions = [
      { field: "pain", line: "I have no pain today.", value: "none" },
      { field: "appetite", line: "I had breakfast.", value: "normal" },
      { field: "mood", line: "I feel wonderful.", value: 5 },
      { field: "medication", line: "I took my medicine.", value: "taken" },
    ] as const;
    const next = additions.find(({ field }) => !(field in reported));
    const followup: ApiSchema<"CompanionTurnResult"> = await (await patient("POST", messages, {
      text: next?.line ?? "I slept badly tonight.",
    })).json();
    if (next) {
      expect(followup.checkin?.[next.field]).toBe(next.value);
      expect((await checkDashboard.snapshot()).checkins.find((r) => r.local_date === draft.local_date)?.values).not.toHaveProperty(next.field);
    }
    expect(await checkDashboard.snapshot()).toEqual(reviewed);

    const content = `Bring the printed care plan to the clinic. Reference ${crypto.randomUUID().slice(0, 8)}.`;
    const visibleInstruction = instructionDashboard.nextUpdate((s) => s.instructions.some((f) => f.text === content));
    updated = await (await clinician("POST", `record-facts/${original!.id}/supersede`, {
      expected_version: original!.version, content, content_patient_language: content,
    })).json() as Fact;
    await visibleInstruction;
    const carePlan = instructionDashboard.page.getByTestId("family-shared-care");
    await expect(carePlan.getByText(content, { exact: true })).toBeVisible();
    await expect(carePlan.getByText(current.text, { exact: true })).toHaveCount(0);
    await expect(carePlan.getByRole("heading")).toHaveCount(1);
    const shared = await instructionDashboard.snapshot();
    expect(shared.instructions).toContainEqual({ id: updated.id, title: current.title, version: current.version + 1, text: content });
    expect(shared.instructions.map((f) => f.id)).not.toContain(current.id);
    for (const dashboard of [checkDashboard, otherDashboard]) await expect(dashboard.page.getByText(content, { exact: true })).toHaveCount(0);
    expect(await checkDashboard.snapshot()).toEqual(reviewed);
    expect(await otherDashboard.snapshot()).toEqual(otherBefore);

    // A routine heartbeat from each socket marks a full delivery cycle without reloading any page.
    await Promise.all(dashboards.map((dashboard) => {
      const before = dashboard.received.length;
      return expect.poll(() => dashboard.received.slice(before).some((f) => JSON.parse(f).type === "refresh"), { timeout: 30_000 }).toBe(true);
    }));
    expect(dashboards.map((dashboard, n) => dashboard.invalidations() - baselines[n])).toEqual([1, 1, 0]);
    for (const dashboard of dashboards) {
      expect(dashboard.received.every((f) => Object.keys(JSON.parse(f)).join(",") === "type")).toBe(true);
      expect(await dashboard.originalDocument.evaluate((original) => original === document)).toBe(true);
      await dashboard.originalDocument.dispose();
    }
  } finally {
    try {
      if (sessionToEnd) await patient("POST", sessionToEnd);
      if (updated && original) await clinician("POST", `record-facts/${updated.id}/supersede`, {
        expected_version: updated.version, content: original.content,
        content_patient_language: original.content_patient_language, structured: original.structured,
      });
      for (const link of links) await link.revoke();
    } finally {
      await Promise.all(contexts.map((ctx) => ctx.close()));
    }
  }
});
