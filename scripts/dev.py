"""Run openATS locally with one command.

    python scripts/dev.py              # start everything and open the browser
    python scripts/dev.py --reset      # recreate the development database first

Signing in locally used to depend on four things lining up by hand: PostgreSQL
running, migrations applied, demo accounts seeded, and the web server proxying
to this API rather than to whatever else happens to hold port 8000. Each step
here is checked, and the last check is a real sign-in through the web server,
so the address printed at the end is known to work.

Ports are chosen, not assumed. If 8000 or 5173 is taken, by another project or
by an openATS left running from yesterday, the next free port is used instead.
Use the address this prints, not one from memory.

Run it with the project's virtualenv Python. Ctrl+C stops the API and the web
server; PostgreSQL is left running.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from types import ModuleType
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
LOCAL_POSTGRES_BIN = ROOT / ".tools" / "postgres" / "pgsql" / "bin"
LOCAL_POSTGRES_DATA = ROOT / ".runtime" / "pgdata"
EXE = ".exe" if sys.platform == "win32" else ""


class Stop(Exception):
    """A step failed; the message says what to do about it."""


def step(message: str) -> None:
    print(f"==> {message}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--reset", action="store_true", help="drop and recreate the development database"
    )
    parser.add_argument("--api-port", type=int, default=8000, help="first port to try for the API")
    parser.add_argument(
        "--web-port", type=int, default=5173, help="first port to try for the web app"
    )
    parser.add_argument("--no-browser", action="store_true", help="do not open a browser")
    args = parser.parse_args()

    try:
        import psycopg  # noqa: F401

        from ats.config import settings
    except ImportError:
        print(
            "openATS is not importable from this Python. Use the project virtualenv:\n"
            "  .venv\\Scripts\\python scripts\\dev.py      (Windows)\n"
            "  .venv/bin/python scripts/dev.py          (macOS, Linux)",
            file=sys.stderr,
        )
        return 1

    cfg = settings()
    seed = load_seed_module()
    children: list[subprocess.Popen[bytes]] = []
    try:
        ensure_postgres(cfg.database_url)
        ensure_database(cfg.database_url, reset=args.reset)
        run_script(
            "db/migrate.py",
            cfg.database_url,
            hint="If a migration changed after it was applied, run with --reset.",
        )
        run_script("db/seed_dev.py", cfg.database_url)

        api_port = free_port(args.api_port)
        api_url = f"http://127.0.0.1:{api_port}"
        step(f"Starting the API on {api_url}")
        api = subprocess.Popen(
            [sys.executable, "-m", "ats"],
            cwd=ROOT,
            env={
                **os.environ,
                "HOST": "127.0.0.1",
                "PORT": str(api_port),
                "DATABASE_URL": cfg.database_url,
            },
        )
        children.append(api)
        wait_for_ats(api_url, cfg.db_role, api)

        web_port = free_port(args.web_port)
        web_url = f"http://127.0.0.1:{web_port}"
        step(f"Starting the web app on {web_url}")
        web = subprocess.Popen(
            vite_command(web_port), cwd=ROOT / "web", env={**os.environ, "ATS_API_URL": api_url}
        )
        children.append(web)
        # Asking the web server rather than the API proves the proxy reaches
        # this API, which is exactly what went wrong when 8000 belonged to
        # something else.
        wait_for_ats(web_url, cfg.db_role, web)

        step("Signing in as the demo administrator")
        check_sign_in(web_url, "dev@example.test", seed.DEV_PASSWORD)

        print()
        print(f"  openATS is running at  {web_url}")
        print(f"  Password for every demo account:  {seed.DEV_PASSWORD}")
        for email, _name, role in seed.DEMO_USERS:
            print(f"    {email:<30} {role}")
        print()
        print("  Email: set it up in the app, under Integrations → Email.")
        print("  Ctrl+C stops the API and the web app.")
        print()
        if not args.no_browser:
            webbrowser.open(web_url)

        while all(child.poll() is None for child in children):
            time.sleep(1)
        raise Stop("A server stopped unexpectedly; its output is above.")
    except Stop as stop:
        print(f"\n{stop}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0
    finally:
        for child in children:
            if child.poll() is None:
                child.terminate()
        for child in children:
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()


def load_seed_module() -> ModuleType:
    """The demo accounts and password, from the script that creates them."""
    spec = importlib.util.spec_from_file_location("seed_dev", ROOT / "db" / "seed_dev.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def ensure_postgres(url: str) -> None:
    import psycopg
    from psycopg.conninfo import make_conninfo

    step("Checking PostgreSQL")
    maintenance = make_conninfo(url, dbname="postgres", connect_timeout=3)
    try:
        psycopg.connect(maintenance).close()
        return
    except psycopg.OperationalError as exc:
        reason = str(exc).strip()

    local = urlparse(url).hostname in {"localhost", "127.0.0.1", "::1"}
    pg_ctl = LOCAL_POSTGRES_BIN / f"pg_ctl{EXE}"
    if not (local and pg_ctl.exists() and (LOCAL_POSTGRES_DATA / "PG_VERSION").exists()):
        raise Stop(
            f"PostgreSQL is not reachable ({reason}).\n"
            "Start it with `docker compose up -d postgres`, or set DATABASE_URL."
        )

    step(f"Starting the local PostgreSQL in {LOCAL_POSTGRES_DATA.relative_to(ROOT)}")
    # Output goes to a file, never a pipe: postgres inherits the handles and
    # would hold a pipe open for as long as it runs.
    result = subprocess.run(
        [
            str(pg_ctl),
            "-D",
            str(LOCAL_POSTGRES_DATA),
            "-l",
            str(ROOT / ".runtime" / "postgres.log"),
            "-w",
            "start",
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        psycopg.connect(maintenance).close()
    except psycopg.OperationalError as exc:
        raise Stop(
            f"PostgreSQL did not start (pg_ctl exited {result.returncode}): {exc}\n"
            "See .runtime/postgres.log."
        ) from exc


def ensure_database(url: str, *, reset: bool) -> None:
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    name = str(conninfo_to_dict(url).get("dbname") or "")
    if not name or name == "postgres":
        raise Stop("DATABASE_URL must name a development database, not the maintenance database.")

    with psycopg.connect(make_conninfo(url, dbname="postgres"), autocommit=True) as conn:
        if reset:
            step(f"Dropping database {name}")
            conn.execute(
                sql.SQL("drop database if exists {} with (force)").format(sql.Identifier(name))
            )
        exists = conn.execute("select 1 from pg_database where datname = %s", (name,)).fetchone()
        if not exists:
            step(f"Creating database {name}")
            conn.execute(sql.SQL("create database {}").format(sql.Identifier(name)))


def run_script(path: str, database_url: str, hint: str = "") -> None:
    step(f"Running {path}")
    result = subprocess.run(
        [sys.executable, path], cwd=ROOT, env={**os.environ, "DATABASE_URL": database_url}
    )
    if result.returncode != 0:
        raise Stop(f"{path} failed; its output is above. {hint}".rstrip())


def port_in_use(port: int) -> bool:
    """Whether anything answers on either loopback address.

    Both are checked because `localhost` may resolve to either, and another
    project listening only on ::1 still captures a browser pointed at
    localhost.
    """
    for family, host in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
        with socket.socket(family, socket.SOCK_STREAM) as probe:
            probe.settimeout(0.3)
            try:
                if probe.connect_ex((host, port)) == 0:
                    return True
            except OSError:
                continue
    return False


def free_port(preferred: int) -> int:
    for port in range(preferred, preferred + 50):
        if not port_in_use(port):
            if port != preferred:
                print(f"    port {preferred} is taken, using {port}")
            return port
    raise Stop(f"No free port between {preferred} and {preferred + 49}.")


def vite_command(port: int) -> list[str]:
    node = shutil.which("node")
    vite = ROOT / "web" / "node_modules" / "vite" / "bin" / "vite.js"
    if not node:
        raise Stop("Node.js was not found on PATH.")
    if not vite.exists():
        raise Stop("The web app's dependencies are missing. Run `npm install` in web/.")
    # Vite itself rather than `npm run dev`, so stopping it stops the server and
    # not just an npm wrapper that leaves Vite holding the port.
    return [node, str(vite), "--host", "127.0.0.1", "--port", str(port), "--strictPort"]


def wait_for_ats(
    base_url: str, role: str, process: subprocess.Popen[bytes], timeout: float = 60
) -> None:
    """Wait until /health answers as openATS, connected to its database.

    Any HTTP answer is not enough: the role in the response is what tells this
    API apart from an unrelated server on the same port.
    """
    deadline = time.monotonic() + timeout
    last = "no response"
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise Stop(f"The server behind {base_url} exited; its output is above.")
        try:
            with urllib.request.urlopen(f"{base_url}/health", timeout=5) as response:
                body = json.load(response)
            if body.get("status") == "ok" and body.get("role") == role:
                return
            last = f"unexpected /health response {body}"
        except (urllib.error.URLError, OSError, ValueError) as exc:
            last = str(exc)
        time.sleep(0.5)
    raise Stop(f"{base_url} did not answer as openATS within {timeout:.0f}s ({last}).")


def check_sign_in(web_url: str, email: str, password: str) -> None:
    request = urllib.request.Request(
        f"{web_url}/api/auth/login",
        data=json.dumps({"email": email, "password": password}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30):
            return
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")
        raise Stop(f"Signing in as {email} failed with {exc.code}: {detail}") from exc


if __name__ == "__main__":
    raise SystemExit(main())
