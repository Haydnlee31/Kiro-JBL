# Develop and verify Kiro

Run commands from the repository root on macOS or Linux. Use synthetic records, test microphones and disposable local databases only. The production service never needs the developer seed accounts.

## Local source setup

Use Python 3.12 or 3.13 with `uv`, Node 24 with `pnpm` 10, and PostgreSQL 17. If you don't already have a local development database listening on `localhost:5433`, start just PostgreSQL using Docker Compose:

```sh
docker compose --env-file /dev/null up -d --wait postgres
```

This development database uses the local-only database, user and password `kiro`. The role must be able to create disposable databases. Do not reuse this role elsewhere. If the port is in use, verify the service belongs to your development environment rather than replacing it.

```sh
export KIRO_IGNORE_DOTENV=1 NEXT_TELEMETRY_DISABLED=1
uv sync --locked
pnpm install --frozen-lockfile
uv run --frozen python scripts/local.py practice --standalone
```

Open [localhost:3017](http://localhost:3017). Omit `--standalone` to use a Next.js development server. Use `--web-port 3018 --api-port 8018` if needed. The launcher starts an API, worker and web server on loopback, with a fresh session key, a unique scratch database and mock AI. It excludes provider keys from child processes. `Ctrl-C` shuts down the services and drops that scratch database. See `.data/local-<web-port>/` for local logs. A force-killed launcher can leave a scratch database behind; verify ownership before any cleanup.

For seeded staff, patient and family scenarios, run `./scripts/dev.sh` instead and use [localhost:3000](http://localhost:3000). The API uses port `8000`. Demo accounts and controls are development-only. Never expose this service to other users.

## Automated checks

```sh
export KIRO_IGNORE_DOTENV=1 NEXT_TELEMETRY_DISABLED=1
pnpm contracts
git diff --exit-code -- packages/contracts
pnpm --filter @kiro/web typecheck
KIRO_TEST_DB=kiro_test_local uv run --frozen pytest -q --tb=short
pnpm --filter @kiro/web exec playwright install chromium
uv run --frozen python scripts/local.py test-practice --standalone
uv run --frozen python scripts/local.py test
```

The Python suite creates or **resets** the named local `kiro_test` or `kiro_test_<suffix>` database. Give each run its own disposable name. Some socket tests use port `8011`. The browser launchers build or serve from `.next-verify` and own a fresh database each time; run them sequentially. Tests marked practice-only are skipped in the seeded run. To focus the seeded suite, append a Playwright argument such as `tests/session-expiry.spec.ts` to `scripts/local.py test`.

The practice suite exercises the production Next.js build, private role switching, sample translations, accessibility, mobile layout, pairing and direct WebRTC. The seeded suite adds simulated speech to test the authenticated caption pipeline, consent withdrawal, staff actions and family grants. Fake microphones and mock providers do **not** prove real audio quality. For further checks:

- [Local LiveKit server and two-browser call](livekit.md#local-verification-without-cloud-or-live-ai)
- [Provider checks and opt-in paid smoke tests](providers.md#run-synthetic-checks)
- [Android build, installation and device smoke test](android.md)

The **Verify Kiro** workflow runs the app checks and builds the practice containers. To repeat the container check locally, run `./scripts/practice.sh` instead of the source launcher and visit `/api/readyz` at the web origin. This uses a temporary in-memory PostgreSQL instance, not the host development database.

## Pilot acceptance

Before admitting users, test a staging deployment with invented identities and no real medical information:

1. Confirm plain HTTP redirects to HTTPS, cookies are secure, developer routes and signup are unavailable, and neither proxy logs nor browser storage expose tokens or message text. Check `/api/readyz` before and after restarting the worker.
2. Provision separate clinic accounts. Confirm a second clinic, unassigned staff and a caregiver with no grants cannot read the conversation. Revoke an active session and verify protected views disappear on connected devices. Test a primary transfer followed by unassignment.
3. Have authorized reviewers exercise each approved provider independently, including the default and saved override. Check translations against originals, dates, negations, quantities and names with fluent speakers. Verify corrections, staff approval, unavailable-provider behavior, spoken output and transcription in each intended language.
4. Use two real devices on separate networks. Check microphone denial, two-way audio, consent off by default, mutual opt-in, mute, withdrawal, reconnect, logout, hangup and room cleanup. Test a long call, poor reception and Android backgrounding. Confirm any missing captions are apparent.
5. If using scheduling, check slot ownership, booking conflicts, transfer, rescheduling, declines and reminders. Confirm the responsible team monitors the inbox and has an independent escalation plan. Test transcript expiry, audit export procedures and restore a backup before sign-off.
