# Deploying Kiro

Use a separate environment and host for each audience. A trial and a real clinic must never share a database, credentials, browser origin or media project. The recipes here do **not** provision DNS, certificates, third-party accounts or paid services. They assume a Linux host, Docker Compose v2, a private configuration store and a reverse proxy running on that host.

## Private HTTPS trial

For invited testers using **fictional information only**, put a dedicated hostname behind an access gateway that supports WebSockets. Restrict who can reach it and rate-limit requests at the edge. On that host run:

```sh
./scripts/practice.sh --host trial.example.org
```

Replace the example with the lowercase DNS hostname, not a URL. Follow the proxy instructions below using that hostname. The flag sets the browser and socket origins; it does not expose ports, set DNS or configure the gateway. The database lives in memory and is lost on shutdown. Stop the launcher when the trial ends. The host must have enough memory for the database and services.

Each visitor can create a workspace. Treat pairing codes as temporary access to **all sample data** in a workspace. A code is single-use; plain browser tabs share cookies. Default limits: 100 active workspaces, two hours each. Expiry blocks access before the hourly cleanup. The bundled direct calls do not include TURN, so users on separate networks may be unable to connect. Do not put AI keys, clinic data or the development server behind this URL.

## Clinic configuration

Use an independently reviewed staging deployment first. Make a private copy of `.env.example` **outside** the checkout, readable only by the service operator. For example, on a fresh host:

```sh
export KIRO_BACKEND_ENV_FILE=/etc/kiro/clinic.env
install -d -m 700 /etc/kiro
test -e "$KIRO_BACKEND_ENV_FILE" || install -m 600 .env.example "$KIRO_BACKEND_ENV_FILE"
```

Populate the file through the deployment's secret manager. Do not put credentials in source, build arguments, web environment variables, URLs sent to browsers, command history or logs. Compose interpolates values: percent-encode database credentials and quote literal values appropriately. Use a clean deployment shell without unrelated exported settings that could override Compose substitutions. Never print the resolved Compose configuration.

- `APP_ENV=production`, `DEMO_CONTROLS_ENABLED=false`, `AUDIO_RECORDING_ENABLED=false`. Generate an independent, cryptographically random `SESSION_SECRET` of at least 32 characters. Rotate deliberately; drain calls and revoke affected sessions first.
- `DATABASE_URL=postgresql+asyncpg://USER:PASSWORD@db.example.org:5432/kiro_clinic?ssl=verify-full`. Replace placeholders. Use a dedicated PostgreSQL database, certificate verification, restricted network access, a least-privilege runtime role and encrypted, restore-tested backups. Install the required CA trust in the runtime. Use a direct or session-affine endpoint: the API needs two long-lived `LISTEN` connections in addition to the API and worker pools. Do not point it at a transaction-only pooler.
- For a single origin, set `WEB_ORIGIN` and `API_BASE_URL` to `https://kiro.example.org`, `WS_PUBLIC_URL` to `wss://kiro.example.org` and leave `EXTRA_ORIGINS` empty. No paths, credentials, wildcards or trailing slash. The web image builds with the **internal** `KIRO_API_ORIGIN=http://api:8000` for `/api` rewrites. Only the public socket and LiveKit locations go to the web runtime.
- `AI_MODE=live` requires a valid server key for the selected `AI_PROVIDER`. Configure the same models and credentials on both services. See [provider approval, switching and smoke checks](providers.md). Review every configured service's processing terms, retention, geography and access with the clinic. Do not remove a key while a clinic still has that override selected.
- Choose [LiveKit or WebRTC with TURN](livekit.md) for cross-network calls. LiveKit provides human media, not hosting for the web app, API, worker or database. Use just **one** always-on API process and one worker. Signaling and assist sockets are process-local; multiple replicas or scale-to-zero will interrupt service.
- Select the clinic time zone, verify local emergency and crisis contacts with the responsible team, set the [retention policy](retention.md) and check notification coverage. The example settings are region-specific. Delivery is **in-app only**, not SMS, email, background mobile push or an emergency dispatch channel. Leave scheduling disabled unless using [Kiro’s own calendar](calendar.md).

## Build, migrate and start

From a reviewed checkout, confirm the target database and take a backup. Before upgrading, drain calls, stop the old API, web and worker, and read [voice retirement](voice-retirement.md). Do not mix versions during the migration. Never seed a real clinic. Startup does not run migrations automatically.

```sh
clinic() { docker compose --env-file "$KIRO_BACKEND_ENV_FILE" -f compose.production.yaml "$@"; }
clinic config --quiet
clinic build
```

Run migrations once as a separate migration owner. Supply `KIRO_MIGRATE_URL` to **only** this command through the secret manager, not the shared runtime file. Grant the runtime role access to application tables and sequences in the application schema, **not** the retired-voice archive. Do not use the runtime account as the migration owner.

```sh
test -n "${KIRO_MIGRATE_URL:-}" && clinic run --rm --no-deps -e KIRO_MIGRATE_URL api alembic upgrade head
unset KIRO_MIGRATE_URL
```

Confirm the migration succeeded and the runtime grants are in place before proceeding. For a fresh database, follow [provisioning](provision.md). Run the operator commands interactively inside the API image, replacing `uv run --frozen python` with `clinic run --rm --no-deps api python`. Create the clinic, a nurse, a patient and the required assignments; verify identities and deliver passwords privately. There is no public production signup or shared default account.

```sh
clinic up -d --wait --wait-timeout 180
clinic ps
curl -fsS http://127.0.0.1:8017/readyz
curl -fsS http://127.0.0.1:3017/api/v1/auth/options
```

The health response should be `{"ok":true}`. Sign-in options must report `practice: false`, no demo accounts and no open caregiver registration. Disable query-string, authorization, cookie, body and WebSocket frame logging on every proxy and monitoring layer. Keep Docker access private: a Docker administrator can read injected secrets.

## HTTPS proxy

Use [`deploy/Caddyfile`](../deploy/Caddyfile) with the hostname in the Caddy service environment as `KIRO_HOST`. Set the variable for the running service as well as validation. Configure DNS, firewall and certificate issuance first. For example:

```sh
KIRO_HOST=kiro.example.org caddy validate --config deploy/Caddyfile
```

Expose only the HTTPS gateway and any required certificate challenge endpoint. Keep `3017`, `8017` and PostgreSQL private. The proxy routes `/v1/events`, `/v1/family/events` and `/v1/ws/*` directly to the API with WebSocket upgrades; `/api/*` and web pages go to Next.js. Do not cache authenticated pages, API responses or nonce-bearing HTML. Preserve `Origin`, allow long-lived sockets, and enforce request, connection and authentication rate limits upstream. Use a separate firewall policy for your chosen media service.

## Operate and recover

- Monitor API `/healthz` for liveness and `/readyz` for the database, notification subscriptions and matching recent worker heartbeat (within 30 seconds). The web origin exposes `/api/readyz`. Readiness is **not** a model, billing, STUN/TURN or LiveKit connectivity check. Alert on worker restarts, queue growth, stalled offers and failed media cleanup. If the database connection drops, subscriptions reconnect and clients refresh their snapshots.
- Run the [acceptance checks](testing.md#pilot-acceptance) after every release. For provider outages, keep human messaging available and communicate any translation gap. Do not reroute data without explicit approval. Confirm the receiving staff member is available before changing an assignment; verify active media ended after offboarding.
- To upgrade, record the running commit and image digests, drain users, stop services, back up, then repeat the build and migration steps. If a migration fails, keep traffic closed, check the schema revision and investigate before retrying. Never stamp past a failure. If incompatible changes are committed, restore a tested backup to a separate database with matching images and reconcile later activity before reopening. Downgrading cannot recreate deleted voice data.
- Review access and audit records, restore procedures, unresolved remote voice cleanup and data retention with accountable staff. This packaging is a pilot baseline, not evidence of clinical validation or regulatory compliance.
