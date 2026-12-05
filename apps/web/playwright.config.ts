import { defineConfig, devices } from "@playwright/test";

const WEB = process.env.KIRO_WEB_URL ?? "http://localhost:3000";
const PORT = new URL(WEB).port || "3000";

// E2E against the running API (http://localhost:8000) and web (http://localhost:3000).
// Use `localhost` (not 127.0.0.1): the API's allowed WebSocket/CSRF origin is http://localhost:3000.
export default defineConfig({
  testDir: "./tests",
  timeout: 120_000,
  expect: { timeout: 20_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [["list"], ["html", { open: "never" }]],
  globalSetup: "./tests/global-setup.ts",
  use: {
    baseURL: WEB,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    permissions: ["microphone"],
    launchOptions: {
      args: [
        "--use-fake-ui-for-media-stream",
        "--use-fake-device-for-media-stream",
        "--autoplay-policy=no-user-gesture-required",
      ],
    },
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: {
    command: `pnpm exec next dev -p ${PORT}`,
    url: `${WEB}/login`,
    reuseExistingServer: true,
    timeout: 120_000,
  },
});
