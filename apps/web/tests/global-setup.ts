import { execFileSync } from "node:child_process";
import path from "node:path";

// Reset synthetic demo data before the suite. Runs from the repo root.
export default async function globalSetup() {
  if (process.env.KIRO_E2E_NO_RESET === "1") return;
  const database = process.env.DATABASE_URL ?? "";
  if (!/^postgresql(?:\+asyncpg)?:\/\/[^/]+@(?:localhost|127\.0\.0\.1):\d+\/kiro_e2e(?:_[a-z0-9_]+)?$/.test(database)
    || process.env.APP_ENV !== "development" || process.env.AI_MODE !== "mock") {
    throw new Error("Refusing to reset a non-test database. Run uv run python scripts/local.py test instead.");
  }
  const root = path.resolve(__dirname, "../../..");
  execFileSync("uv", ["run", "--frozen", "python", "-m", "kiro_api.seed", "--reset"], {
    cwd: root, stdio: "inherit", env: { ...process.env, KIRO_IGNORE_DOTENV: "1" },
  });
}
