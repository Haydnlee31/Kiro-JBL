# Human calls with LiveKit

Kiro defaults to `CALL_MEDIA_PROVIDER=webrtc`: browsers exchange audio directly and the Kiro API
relays signaling. Setting `CALL_MEDIA_PROVIDER=livekit` on the API sends human audio through a
LiveKit SFU instead. No browser API key, separate agent, webhook receiver or database migration is
needed for this switch. Companion voice, captions and interpreter playback still use Kiro sockets.
Use synthetic data only. The SFU handles human audio even when captions are off; this integration
does not enable end-to-end encryption through the SFU or request room recordings.

## Direct WebRTC and relays

The local trial needs no third-party relay. Without ICE servers a direct call generally works
only on the same device or a reachable local network. For a clinic, test from separate mobile
and restricted networks. Either deploy LiveKit or supply trusted STUN and TURN servers:

```ini
CALL_MEDIA_PROVIDER=webrtc
WEBRTC_STUN_URLS=stun:relay.example.org:3478
WEBRTC_TURN_URLS=turn:relay.example.org:3478?transport=udp,turns:relay.example.org:5349?transport=tcp
```

Inject `WEBRTC_TURN_SECRET` into the API and worker, not the web build. Use the same
random secret (at least 32 characters without spaces) as the TURN server's REST shared secret.
Kiro issues short-lived credentials covering the call duration and reconnect grace. Do not put
credentials in URLs. Restrict relay destinations, authenticate clients, monitor quotas and test
credential expiry. Browsers may reveal network addresses to peers and infrastructure. TURN
relays media; it does not host Kiro or provide transcription. These settings do not configure
LiveKit's own ICE servers.

## Deploy

Install the locked dependencies (`uv sync --locked`, `pnpm install --frozen-lockfile`) and deploy the
web and API builds together. Use a separate LiveKit project or server per environment, without
automatic agents, recording, or egress. Choose one:

- **LiveKit Cloud:** create a dedicated project, copy its `wss://…livekit.cloud` project URL, and
  generate an API key and secret in the project's settings. Use that same project for the browser
  connection and the API's RoomService requests. Check applicable quotas and billing before use.
- **Self-hosted:** follow the [deployment guide](https://docs.livekit.io/transport/self-hosting/deployment/)
  and [server configuration](https://github.com/livekit/livekit/blob/master/config-sample.yaml).
  Provision a dedicated key pair with `livekit-server generate-keys`. Put that pair under `keys`
  in the server's protected YAML and set `room.auto_create: false` (nested YAML as shown below).
  Kiro explicitly creates rooms. Point a trusted TLS hostname at the server: terminate HTTPS/WSS
  on 443, forward WebSocket upgrades and `/twirp/` requests to port 7880, and keep 7880 private.
  Advertise a reachable media IP. Allow ICE/TCP 7881 and UDP 50000–60000, or use UDP mux 7882
  in place of the UDP range. Configure TURN/TLS for restrictive networks; see the
  [firewall guide](https://docs.livekit.io/transport/self-hosting/ports-firewall/).

Set these **server-side** variables on the Kiro API. Replace the example values and inject secrets
from a secret manager. Do not use `NEXT_PUBLIC_*` for credentials or put them in the web build.

```dotenv
APP_ENV=production
CALL_MEDIA_PROVIDER=livekit
LIVEKIT_URL=wss://voice.example.org
LIVEKIT_API_KEY=<project-key>
LIVEKIT_API_SECRET=<project-secret>
LIVEKIT_TOKEN_TTL_S=120
SESSION_SECRET=<independent-random-session-signing-secret>
API_BASE_URL=https://api.example.org
WS_PUBLIC_URL=wss://api.example.org
WEB_ORIGIN=https://kiro.example.org
```

`LIVEKIT_URL` must be an origin without a path, user info, query or fragment. Only development
loopback can use `ws://`. Both credentials must be nonempty without whitespace; the secret must
have at least 32 characters. `LIVEKIT_TOKEN_TTL_S` accepts 30–300 seconds and is capped by
`MEDIA_TOKEN_TTL_S` (default 120). Invalid configuration fails startup. A provider error during
room creation returns `503 media_unavailable`; Kiro never silently switches to peer-to-peer.
Drain calls and confirm room cleanup before changing providers, projects or keys. Existing calls
cannot change transport. To revert after draining, set `CALL_MEDIA_PROVIDER=webrtc` and restart.

Keep `WS_PUBLIC_URL` pointed at **Kiro**, not LiveKit. Serve the web app over HTTPS, set its
`KIRO_API_ORIGIN` at build time to the API's HTTP(S) origin, and give the web server the same
public `WS_PUBLIC_URL` and `LIVEKIT_URL` at runtime for its browser security policy. Never give
the web server LiveKit signing credentials. Disable query-string logging on proxies for WebSockets and do not log media-token
responses. Start with one always-on API process (ASGI lifespan enabled, no scale-to-zero):
Kiro's signaling and private assist connections are process-local. Provision continuous CPU for
cleanup even when no HTTP requests are arriving.

## Access and lifecycle

`POST /v1/calls/{id}/media-token` requires a signed-in call participant with conversation access
and CSRF protection. Only the caller may join while ringing. After provisioning the two-seat room,
Kiro rechecks the call under a row lock before issuing credentials. The response is not cacheable.

- Top-level `url` and `token` are for Kiro only. Direct signaling revalidates the call, room,
  participant and state; it rejects Companion and LiveKit credentials.
- In LiveKit mode, `livekit.url` and `livekit.token` are for the LiveKit client. The server signs a
  [participant JWT](https://docs.livekit.io/frontends/reference/tokens-grants/) for one opaque room
  and the alias `caller` or `callee`. It grants subscription and microphone publishing, not room
  administration, data publication, camera, screen sharing, or metadata changes. It contains no
  patient name, account ID or conversation ID. The client [subscribes manually](https://docs.livekit.io/transport/media/subscribe/)
  to the other alias's microphone. Muting stops outgoing audio and caption PCM. PCM for captions
  requires both participants' consent; synthesized interpreter audio goes only to the opted-in
  listener over the Kiro assist socket, not through the shared SFU room.
- The API polls authenticated [RoomService](https://docs.livekit.io/reference/other/roomservice-api/)
  every three seconds after the previous pass finishes. Budget approximately 20 `ListRooms` calls
  per minute per API process even when idle, plus `ListParticipants` for open Kiro rooms. Only
  `ACTIVE` caller and callee entries make a call active. A failed poll is not a participant leave.
  A missing peer starts reconnect grace (default 30 seconds) once observed. SDK reconnection and
  rejoining the same call during grace do not require a new call.
- Ending, declining or canceling schedules immediate `DeleteRoom`. Reconciliation retries cleanup
  for terminal database calls after timeouts, failures, restarts, or room recreation. It never
  deletes a project room based on its name prefix alone. Local socket cleanup runs independently
  of the SFU. Alert on repeated `kiro.livekit` warnings: API or network outages delay reconciliation.
  A JWT's expiry limits **initial join**, not the duration of a connected session. LiveKit can
  refresh credentials. Deletion is not universal instant token revocation; disabling room
  auto-creation on self-hosted servers also blocks recreation with a still-valid join token.

## Local verification without Cloud or live AI

Install [LiveKit Server](https://docs.livekit.io/transport/self-hosting/local/), the PostgreSQL
client tools (`createdb`), OpenSSL, and the locked Kiro dependencies. The following loopback-only
setup was tested with LiveKit Server 1.14.0. It uses
fresh credentials instead of the short built-in development secret. Run from the repository root
in a dedicated shell, with local Postgres available on port 5433 and the `kiro` test role allowed to
create databases. Use a **new, disposable** database; do not reset an existing one.

```sh
set -e
export LIVEKIT_API_KEY=kirolocal LIVEKIT_API_SECRET="$(openssl rand -hex 32)"
export CALL_MEDIA_PROVIDER=livekit LIVEKIT_URL=ws://127.0.0.1:17880
LIVEKIT_CONFIG="
port: 17880
bind_addresses: [127.0.0.1]
rtc:
  node_ip: 127.0.0.1
  use_external_ip: false
  tcp_port: 0
  udp_port: 17882
  enable_loopback_candidate: true
  ips:
    includes: [127.0.0.0/8]
room:
  auto_create: false
keys:
  $LIVEKIT_API_KEY: '$LIVEKIT_API_SECRET'
logging:
  level: warn
" livekit-server &
server_pid=$!
trap 'kill "$server_pid" 2>/dev/null || true' EXIT

db="kiro_e2e_lk_$(openssl rand -hex 6)"
PGPASSWORD=kiro createdb -h localhost -p 5433 -U kiro --maintenance-db=kiro "$db"
export DATABASE_URL="postgresql+asyncpg://kiro:kiro@localhost:5433/$db"
export KIRO_MIGRATE_URL="$DATABASE_URL"
export APP_ENV=development SESSION_SECRET="$(openssl rand -hex 32)"
export KIRO_IGNORE_DOTENV=1 AI_MODE=mock TTS_ENABLED=false READBACKS_ENABLED=false
export GEMINI_API_KEY='' GOOGLE_API_KEY='' OPENAI_API_KEY=''
export WEB_ORIGIN=http://localhost:13009 API_BASE_URL=http://localhost:18009 WS_PUBLIC_URL=ws://localhost:18009
uv run alembic upgrade head
uv run python -m kiro_api.seed --if-empty
uv run uvicorn kiro_api.main:app --host 127.0.0.1 --port 18009 --no-access-log
```

In a second shell **without LiveKit secrets**, start the web app. `NEXT_PUBLIC_KIRO_E2E=1`
enables browser-test audio diagnostics; never use it in a distributed build.

```sh
NEXT_PUBLIC_KIRO_E2E=1 WS_PUBLIC_URL=ws://localhost:18009 LIVEKIT_URL=ws://127.0.0.1:17880 KIRO_API_ORIGIN=http://127.0.0.1:18009 \
  pnpm --filter @kiro/web exec next dev --hostname 127.0.0.1 -p 13009
```

In a third shell with Playwright Chromium installed, run:

```sh
KIRO_E2E_NO_RESET=1 KIRO_WEB_URL=http://localhost:13009 KIRO_CALL_E2E_PROVIDER=livekit \
  pnpm --filter @kiro/web exec playwright test tests/livekit.spec.ts --reporter=list
KIRO_TEST_DB="kiro_test_lk_$(openssl rand -hex 6)" uv run --frozen pytest -q tests/integration/test_livekit_media.py
```

`KIRO_E2E_NO_RESET=1` bypasses the suite's normal database reset. The Python tests **do** reset
their own disposable `KIRO_TEST_DB`. The browser tests use separate nurse and patient contexts,
synthetic microphones, consent on/off, mute/unmute, private interpreter state, peer rejoin,
hangup and logout during a call. Allow for reconnect grace after logout. These tests do not
validate production speech quality. Check that no room remains. To compare
direct mode, restart only the API with `CALL_MEDIA_PROVIDER=webrtc` and rerun the browser command
with `KIRO_CALL_E2E_PROVIDER=webrtc`. Stop the local services and remove only the disposable
databases you created when finished.
