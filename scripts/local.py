"""Run Kiro on loopback with a new disposable database, no provider keys and no .env file."""

from __future__ import annotations

import argparse
import asyncio
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path

import asyncpg

ROOT = Path(__file__).resolve().parents[1]
BASE = "postgresql://kiro:kiro@localhost:5433/kiro"


async def database(name: str, create: bool) -> None:
    try:
        connection = await asyncpg.connect(BASE, timeout=5)
    except (OSError, asyncpg.PostgresError) as error:
        raise SystemExit("Local Postgres unavailable. Run docker compose up -d --wait postgres first.") from error
    try:
        if create:
            await connection.execute(f'CREATE DATABASE "{name}"')
        else:
            await connection.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
    finally:
        await connection.close()


@contextmanager
def service(command: list[str], env: dict[str, str], log: Path):
    with log.open("w") as output:
        process = subprocess.Popen(
            command, env=env, stdout=output, stderr=subprocess.STDOUT, cwd=ROOT, start_new_session=True,
        )
        try:
            yield process
        finally:
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                process.wait()


def wait_for(url: str, processes: list[subprocess.Popen], logs: Path) -> None:
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        if any(process.poll() is not None for process in processes):
            break
        try:
            with urllib.request.urlopen(url, timeout=3) as response:
                if response.status == 200:
                    return
        except (OSError, urllib.error.URLError):
            time.sleep(0.5)
    raise SystemExit(f"Kiro did not start at {url}. See {logs}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["practice", "demo", "test", "test-practice"], nargs="?", default="practice")
    parser.add_argument("--web-port", type=int, default=3017)
    parser.add_argument("--api-port", type=int, default=8017)
    parser.add_argument("--standalone", action="store_true", help="Build and serve the packaged Next.js app for practice.")
    args, extra = parser.parse_known_args()
    testing = args.mode.startswith("test")
    practice = args.mode.endswith("practice")
    if args.standalone and not practice:
        parser.error("Use --standalone with practice or test-practice.")
    if extra and not testing:
        parser.error("Playwright options are only available in test modes.")
    if args.web_port == args.api_port:
        parser.error("Use separate web and API ports.")
    for port in [args.web_port, args.api_port]:
        if not 1024 <= port <= 65535:
            parser.error("Use ports from 1024 to 65535.")
        try:
            with socket.socket() as probe:
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                probe.bind(("127.0.0.1", port))
        except OSError:
            parser.error(f"Port {port} unavailable. Select --web-port and --api-port.")
    web = f"http://localhost:{args.web_port}"
    api = f"http://localhost:{args.api_port}"
    name = ("kiro_practice_" if practice else "kiro_e2e_") + secrets.token_hex(8)
    url = f"postgresql+asyncpg://kiro:kiro@localhost:5433/{name}"
    keep = ("HOME", "PATH", "LANG", "LC_ALL", "TMPDIR", "USER", "CI", "PLAYWRIGHT_BROWSERS_PATH", "TERM")
    common = {key: os.environ[key] for key in keep if key in os.environ}
    common.update({
        "APP_ENV": "practice" if practice else "development", "AI_MODE": "mock", "KIRO_IGNORE_DOTENV": "1",
        "KIRO_WEB_URL": web, "KIRO_API_ORIGIN": api, "NEXT_TELEMETRY_DISABLED": "1",
        "WS_PUBLIC_URL": f"ws://localhost:{args.api_port}",
        "NEXT_DIST_DIR": ".next-verify" if testing else ".next", "KIRO_E2E_NO_RESET": "1",
        "KIRO_CALL_E2E_PROVIDER": "webrtc", "KIRO_PRACTICE_E2E": "1" if practice else "0",
        "NEXT_PUBLIC_KIRO_E2E": "1" if testing else "0", "KIRO_STANDALONE_E2E": "1" if args.standalone else "0",
    })
    backend = {
        **common, "DATABASE_URL": url, "KIRO_MIGRATE_URL": url, "SESSION_SECRET": secrets.token_hex(32),
        "WEB_ORIGIN": web, "API_BASE_URL": api,
    }
    if not (ROOT / "apps/web/node_modules/.bin/next").is_file():
        subprocess.run(["pnpm", "install", "--frozen-lockfile"], cwd=ROOT, env=common, check=True)
    logs = ROOT / ".data" / f"local-{args.web_port}"
    logs.mkdir(parents=True, exist_ok=True)
    python = [sys.executable, "-m"]
    frontend = ["pnpm", "--filter", "@kiro/web", "exec"]
    web_command = [*frontend, "next", "dev", "-H", "127.0.0.1", "-p", str(args.web_port)]
    web_env = common
    if args.standalone:
        subprocess.run([*frontend, "next", "build"], env=common, cwd=ROOT, check=True)
        dist = ROOT / "apps/web" / common["NEXT_DIST_DIR"]
        output = dist / "standalone/apps/web"
        shutil.copytree(dist / "static", output / dist.name / "static", dirs_exist_ok=True)
        web_command = ["node", str(output / "server.js")]
        web_env = {**common, "HOSTNAME": "127.0.0.1", "PORT": str(args.web_port)}
    asyncio.run(database(name, True))
    try:
        subprocess.run([*python, "alembic", "upgrade", "head"], env=backend, cwd=ROOT, check=True)
        if not practice:
            subprocess.run([*python, "kiro_api.seed"], env=backend, cwd=ROOT, check=True)
        with ExitStack() as stack:
            entry = ["browser_api:app", "--app-dir", "tests"] if args.mode == "test" else ["kiro_api.main:app"]
            commands = [
                ("api", [*python, "uvicorn", *entry, "--host", "127.0.0.1", "--port", str(args.api_port),
                         "--no-access-log", "--no-server-header", "--ws-max-size", "65536"], backend),
                ("worker", [*python, "kiro_worker"], backend),
                ("web", web_command, web_env),
            ]
            processes = [stack.enter_context(service(command, env, logs / f"{label}.log")) for label, command, env in commands]
            wait_for(f"{api}/readyz", processes, logs)
            wait_for(f"{web}/login", processes, logs)
            print(f"Kiro {args.mode}: {web} · simulated AI · data removed on exit. Logs: {logs}", flush=True)
            if testing:
                selection = ["practice.spec.ts"] if practice else []
                return subprocess.run(
                    [*frontend, "playwright", "test", *selection, *extra], cwd=ROOT, env=common, check=False
                ).returncode
            while all(process.poll() is None for process in processes):
                time.sleep(1)
            raise SystemExit(f"One of the services stopped. See {logs}")
    finally:
        asyncio.run(database(name, False))


def stop(*_args):
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, stop)
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("Kiro stopped.")
