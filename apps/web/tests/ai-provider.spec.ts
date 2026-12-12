import { expect, test } from "@playwright/test";
import { ACCOUNTS, login, nurseReady } from "./helpers";

test("staff with permission can change and restore the clinic AI provider", async ({ page }) => {
  let selection = "default";
  await page.route("**/api/v1/me", async (route) => {
    const response = await route.fetch();
    const user = await response.json();
    await route.fulfill({ response, json: { ...user, capabilities: [...user.capabilities, "manage_ai_provider"] } });
  });
  await page.route("**/api/v1/settings/ai-provider", async (route) => {
    if (route.request().method() === "PATCH") {
      expect(route.request().headers()["x-kiro-csrf"]).toBeTruthy();
      selection = route.request().postDataJSON().provider;
    }
    await route.fulfill({ json: {
      active: selection === "default" ? "gemini" : selection,
      overridden: selection !== "default", default: "gemini", configured: ["gemini", "openai"],
    } });
  });
  await login(page, ACCOUNTS.aisha);
  await nurseReady(page);
  for (const choice of ["OpenAI", "Server default (Google Gemini)"]) {
    await page.getByTestId("settings-menu").click();
    await page.getByText("Clinic AI provider", { exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "Clinic AI provider" });
    await expect(dialog).toContainText(`Currently using ${selection === "default" ? "Google Gemini" : "OpenAI"}`);
    const apply = dialog.getByRole("button", { name: "Apply to clinic" });
    await expect(apply).toBeDisabled();
    await dialog.getByRole("radio", { name: choice, exact: true }).check();
    await apply.click();
    await expect(dialog).toHaveCount(0);
    expect(selection).toBe(choice === "OpenAI" ? "openai" : "default");
  }
});
