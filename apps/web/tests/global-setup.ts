import { execSync } from "node:child_process";
import path from "node:path";

// Reset synthetic demo data before the suite. Runs from the repo root.
export default async function globalSetup() {
  if (process.env.KIRO_E2E_NO_RESET) return; // shared dev DB in use by others
  const root = path.resolve(__dirname, "../../..");
  execSync("uv run python -m kiro_api.seed --reset", { cwd: root, stdio: "inherit" });
}
