import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import type { TranscriptSegment } from "@kiro/contracts";
import { captionChecks } from "../lib/callChecks";

// The staff call's Brief and Kiro panels, on the scripted design demo (/design/staff-call): no API, LiveKit or provider.
// ?t=60 starts the script after the flagged line and the appointment request.

const seg = (over: Partial<TranscriptSegment>): TranscriptSegment =>
  ({
    id: "s", call_id: "c1", speaker_role: "patient", speaker: { id: "pt", display_name: "Mr Tan", role: "patient" }, utterance_seq: 1,
    revision: 1, state: "final", text: "我每天吃三粒", machine_text: null, language: "zh", timing_kind: "segment", started_at: "", ended_at: null,
    provider: "x", provider_confidence: null, uncertainty_reasons: [], flagged: false, correction_reason: null, translation: null,
    shown_to_listener_at: null, ...over,
  }) as TranscriptSegment;
const tr = (spans: string[], clarification = false, status: "ready" | "pending" = "ready") =>
  ({ target_language: "en", text: "I take two tablets", status, provider: "x", source_revision: 1, clarification_needed: clarification, uncertain_spans: spans, critical_entities: [] });

test("checks come only from the other person's flagged, finished translations", () => {
  expect(captionChecks([seg({ translation: tr(["check:number_mismatch", "two tablets"], true) })], "nurse")).toMatchObject([{ kind: "number", spans: ["two tablets"] }]);
  expect(captionChecks([seg({ translation: tr(["check:negation_mismatch"]) })], "nurse")[0].kind).toBe("negation");
  expect(captionChecks([seg({ translation: tr([], true) })], "nurse")[0].kind).toBe("unclear");
  // Not flagged, still translating, still being spoken, or the nurse's own words: nothing to check.
  expect(captionChecks([seg({ translation: tr(["two tablets"]) })], "nurse")).toEqual([]);
  expect(captionChecks([seg({ translation: tr(["check:number_mismatch"], true, "pending") })], "nurse")).toEqual([]);
  expect(captionChecks([seg({ state: "partial", translation: tr(["check:number_mismatch"]) })], "nurse")).toEqual([]);
  expect(captionChecks([seg({ speaker: { id: "nurse", display_name: "Ben", role: "nurse" }, translation: tr(["check:number_mismatch"]) })], "nurse")).toEqual([]);
});

test.describe("staff call panels (demo)", () => {
  test("wide screens show Brief and Kiro beside the call; a check jumps to its line; one tap sends the offer", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/design/staff-call?t=60");
    const brief = page.getByTestId("call-brief");
    const kiro = page.getByTestId("call-kiro");
    await expect(brief).toBeVisible();
    await expect(kiro).toBeVisible();
    await expect(brief).toContainText("Penicillin");
    await expect(kiro).toContainText("Staff only");
    await expect(page.getByTestId("open-call-kiro")).toBeHidden(); // no edge tabs when the panels fit

    const check = kiro.getByTestId("call-check");
    await expect(check).toHaveCount(1);
    await expect(check).toContainText("two tablets");
    await check.getByRole("button", { name: /Show this line/ }).click();
    const line = page.locator('[data-testid="staff-caption"][data-seg="seg-2"]');
    await expect(line).toHaveClass(/target/);
    await check.getByRole("button", { name: "Checked with the patient" }).click();
    await expect(check).toHaveCount(0);

    const card = kiro.getByTestId("suggestion-card");
    await expect(card).toHaveAttribute("data-status", "pending");
    // Both were produced during this call, so they say so (older ones read "from an earlier call" / "Before this call").
    await expect(card.getByTestId("suggestion-source")).toHaveText(/heard on this call/i);
    await expect(kiro.locator("#kiro-summary")).toHaveText("So far");
    await card.getByTestId("send-suggestion").click();
    await expect(card.getByTestId("suggestion-status")).toHaveAttribute("data-status", "offered");
    await expect(card.getByTestId("suggestion-status")).toHaveAttribute("data-status", "booked", { timeout: 10_000 });
    // No invented confidence numbers in Kiro's panel.
    expect(await kiro.innerText()).not.toMatch(/\d+\s?%/);
  });

  test("narrow screens open each panel as a sheet; Escape closes the sheet, not the call", async ({ page }) => {
    await page.setViewportSize({ width: 1024, height: 768 });
    await page.goto("/design/staff-call?t=60");
    await expect(page.getByTestId("call-kiro")).toBeHidden();
    const tab = page.getByTestId("open-call-kiro");
    await expect(tab).toContainText("2"); // the check and the pending offer
    await tab.click();
    await expect(page.getByTestId("call-kiro")).toBeVisible();
    await expect(page.getByTestId("call-kiro")).toBeFocused(); // keyboard users land in the sheet
    await page.keyboard.press("Escape");
    await expect(page.getByTestId("call-kiro")).toBeHidden();
    await expect(tab).toBeFocused(); // and come back to the tab they opened it from
    await expect(page.getByTestId("staff-call-panel")).toBeVisible();
    await expect(page.getByTestId("return-to-call")).toHaveCount(0);
    // Confirming the flagged line in the sheet also clears it from the tab's count.
    await tab.click();
    await page.getByTestId("call-kiro").getByRole("button", { name: "Checked with the patient" }).click();
    await page.keyboard.press("Escape");
    await expect(tab).toContainText("1");
    await page.getByTestId("open-call-brief").click();
    await expect(page.getByTestId("call-brief")).toBeVisible();
    await page.getByRole("button", { name: "Close brief" }).click();
    await expect(page.getByTestId("call-brief")).toBeHidden();
  });

  test("before Kiro has anything, its panel says what will appear instead of sitting empty", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/design/staff-call");
    const kiro = page.getByTestId("call-kiro");
    await expect(kiro.getByTestId("call-summary-empty")).toContainText("Listening");
    await expect(kiro.getByTestId("call-check")).toHaveCount(0);
    await expect(kiro.getByRole("button")).toHaveCount(0); // nothing to press yet (the close button only exists on narrow screens)
    await page.waitForTimeout(900);
    const r = await new AxeBuilder({ page }).include('[data-testid="call-kiro"]').withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
    expect(r.violations.map((v) => v.id)).toEqual([]);
  });

  test("a11y: the call with both panels", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/design/staff-call?t=60");
    await expect(page.getByTestId("call-kiro").getByTestId("suggestion-card")).toBeVisible();
    await page.waitForTimeout(900); // entrance animations settle
    const r = await new AxeBuilder({ page }).include("dialog").withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
    expect(r.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`)).toEqual([]);
  });

  test("a11y: Kiro open as a sheet on a narrow screen", async ({ page }) => {
    await page.setViewportSize({ width: 1024, height: 768 });
    await page.goto("/design/staff-call?t=60");
    await page.getByTestId("open-call-kiro").click();
    await expect(page.getByTestId("call-kiro").getByTestId("suggestion-card")).toBeVisible();
    await page.waitForTimeout(900);
    const r = await new AxeBuilder({ page }).include('[data-testid="call-kiro"]').withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
    expect(r.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`)).toEqual([]);
  });
});
