"""Run a real HTTP load test against an isolated synthetic openATS installation.

    .venv/Scripts/python.exe scripts/load_test.py --pg-bin .tools/postgres/pgsql/bin

No existing DATABASE_URL or installation is used. PostgreSQL, the API and client
run on this host; results describe this local configuration, not production capacity.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import hashlib
import json
import math
import os
import platform
import random
import socket
import subprocess
import sys
import time
import uuid
from collections import Counter, defaultdict
from pathlib import Path

import httpx
import psycopg
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row

from ats.core.auth import hash_password
from ats.core.search import COUNT_AHEAD

ROOT = Path(__file__).resolve().parents[1]
CASES = (
    "search",
    "search",
    "text_search",
    "filtered_search",
    "profile",
    "profile",
    "board",
    "jobs",
    "analytics",
    "note",
)


def free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def percentile(values, fraction):
    return (
        round(sorted(values)[max(0, math.ceil(len(values) * fraction) - 1)], 2) if values else None
    )


def summarize(samples, elapsed):
    times = [row["ms"] for row in samples]
    successful_times = [row["ms"] for row in samples if row["ok"]]
    failures = [row for row in samples if not row["ok"]]
    return {
        "requests": len(samples),
        "errors": len(failures),
        "error_percent": round(100 * len(failures) / len(samples), 2) if samples else 0,
        "requests_per_second": round(len(samples) / elapsed, 2),
        "successful_requests_per_second": round((len(samples) - len(failures)) / elapsed, 2),
        "p50_ms": percentile(times, 0.50),
        "p95_ms": percentile(times, 0.95),
        "p99_ms": percentile(times, 0.99),
        "successful_p50_ms": percentile(successful_times, 0.50),
        "successful_p95_ms": percentile(successful_times, 0.95),
        "successful_p99_ms": percentile(successful_times, 0.99),
        "max_ms": round(max(times), 2) if times else None,
        "response_bytes": sum(row["bytes"] for row in samples),
        "statuses": dict(Counter(str(row["status"]) for row in samples)),
        "error_examples": failures[:3],
    }


def setup(db, clients, jobs, password, account_role="mixed"):
    org = uuid.uuid4()
    db.execute("insert into organization(id,name,slug) values(%s,'Load Test','load-test')", (org,))
    db.execute("select install_org_defaults(%s)", (org,))
    users = []
    hashed = hash_password(password)
    for index in range(clients):
        user = uuid.uuid4()
        email = f"worker-{index}@load.example.test"
        if account_role == "mixed":
            role = "hiring_manager" if index % 4 == 0 else "recruiter"
        else:
            role = account_role
        db.execute(
            "insert into app_user(id,email,full_name) values(%s,%s,%s)",
            (user, email, f"Load Worker {index}"),
        )
        db.execute(
            "insert into membership(org_id,user_id,role) values(%s,%s,%s)", (org, user, role)
        )
        db.execute(
            "insert into user_credential(user_id,kind,secret) values(%s,'password',%s)",
            (user, hashed),
        )
        users.append({"id": user, "email": email})
    # The fixture owner may seed all jobs; measured callers have ordinary team roles.
    owner = uuid.uuid4()
    db.execute(
        "insert into app_user(id,email,full_name)"
        " values(%s,'owner@load.example.test','Load Owner')",
        (owner,),
    )
    db.execute("insert into membership(org_id,user_id,role) values(%s,%s,'admin')", (org, owner))
    db.execute(
        "create temporary table load_jobs(n integer,id uuid,applied uuid,review uuid,hired uuid)"
    )
    job_ids = []
    for n in range(1, jobs + 1):
        job = uuid.uuid4()
        job_ids.append(str(job))
        db.execute(
            "insert into job(id,org_id,reference,title,status,created_by,opened_at)"
            " values(%s,%s,%s,%s,'open',%s,now()-interval '90 days')",
            (job, org, f"LOAD-{n:03}", f"Load Engineer {n}", owner),
        )
        stages = {
            row["kind"]: row["id"]
            for row in db.execute("select id,kind::text from job_stage where job_id=%s", (job,))
        }
        db.execute(
            "insert into load_jobs values(%s,%s,%s,%s,%s)",
            (n, job, stages["applied"], stages["review"], stages["hired"]),
        )
        for user in users:
            db.execute(
                "insert into job_team_member(org_id,job_id,user_id,role)"
                " values(%s,%s,%s,'recruiter')",
                (org, job, user["id"]),
            )
    for skill in ("Python", "PostgreSQL", "Go"):
        db.execute("insert into skill(org_id,name) values(%s,%s)", (org, skill))
    reason = db.execute(
        "select id from reason_code where org_id=%s and category='rejection'"
        " and not requires_note order by code limit 1",
        (org,),
    ).fetchone()["id"]
    foreign_org = uuid.uuid4()
    foreign_candidate = uuid.uuid4()
    db.execute(
        "insert into organization(id,name,slug) values(%s,'Foreign Load','foreign-load')",
        (foreign_org,),
    )
    db.execute(
        "insert into candidate(id,org_id,first_name,last_name) values(%s,%s,'Forbidden','Load')",
        (foreign_candidate, foreign_org),
    )
    return {
        "org": org,
        "owner": owner,
        "reason": reason,
        "jobs": jobs,
        "job_ids": job_ids,
        "users": users,
        "foreign_candidate": str(foreign_candidate),
    }


def seed(db, state, first, last):
    script = (ROOT / "scripts/load_fixture.sql").read_text(encoding="utf-8")
    started = time.perf_counter()
    for start in range(first, last + 1, 500):
        with db.transaction(), psycopg.ClientCursor(db) as cursor:
            cursor.execute(script, {**state, "start": start, "end": min(start + 499, last)})
        print(f"seeded {min(start + 499, last):,}/{last:,}", flush=True)
    db.execute("analyze")
    state["candidate_ids"] = [
        str(row["id"])
        for row in db.execute(
            "select id from candidate where org_id=%s order by id limit 200", (state["org"],)
        )
    ]
    return round(time.perf_counter() - started, 2)


async def clients_for(base, state, password, timeout):
    clients = []
    try:
        for user in state["users"]:
            client = httpx.AsyncClient(
                base_url=base,
                timeout=httpx.Timeout(timeout, connect=3),
                limits=httpx.Limits(max_connections=1, max_keepalive_connections=1),
            )
            clients.append(client)
            response = await client.post(
                "/api/auth/login", json={"email": user["email"], "password": password}
            )
            response.raise_for_status()
            token = response.cookies.get("ats_session")
            if not token:
                raise RuntimeError("Login did not issue a workspace session")
            client.cookies.clear()
            client.headers["Authorization"] = "Bearer " + token
        return clients
    except BaseException:
        await asyncio.gather(*(client.aclose() for client in clients))
        raise


async def request(client, case, state, rng):
    candidate = rng.choice(state["candidate_ids"])
    job = rng.choice(state["job_ids"])
    routes = {
        "search": "/api/candidates/search?limit=25",
        "text_search": "/api/candidates/search?q=Python&limit=25",
        "filtered_search": f"/api/candidates/search?q=Python&job_id={job}&status_filter=active",
        "profile": f"/api/candidates/{candidate}/profile",
        "board": f"/api/jobs/{job}/board",
        "jobs": "/api/jobs",
        "analytics": "/api/analytics?days=90",
        "note": f"/api/candidates/{candidate}/notes",
    }
    started = time.perf_counter()
    request_id = uuid.uuid4().hex
    headers = {"X-Request-ID": request_id}
    result = {
        "endpoint": case,
        "ok": False,
        "status": "exception",
        "bytes": 0,
        "request_id": request_id,
    }
    try:
        response = (
            await client.post(
                routes[case], json={"body_md": "Synthetic load-test note"}, headers=headers
            )
            if case == "note"
            else await client.get(routes[case], headers=headers)
        )
        result.update(status=response.status_code, bytes=len(response.content))
        response.raise_for_status()
        body = response.json()
        if case in ("search", "text_search", "filtered_search"):
            assert body["total"] >= 0 and len(body["hits"]) <= 25
            if case == "search":
                # Blank searches count only a window ahead of the first page.
                window = max(25, COUNT_AHEAD)
                assert body["total"] == min(state["size"], window), body["total"]
                assert body["total_capped"] is (state["size"] > window)
                assert len(body["hits"]) == min(25, state["size"])
        elif case == "profile":
            assert body["candidate"]["id"] == candidate
        elif case == "board":
            assert body["job_id"] == job
        elif case == "jobs":
            assert len(body) == state["jobs"]
        elif case == "note":
            assert response.status_code == 201
        result["ok"] = True
    except (httpx.HTTPError, ValueError, KeyError, AssertionError) as error:
        result["error"] = type(error).__name__ + ": " + str(error)[:200]
    result["ms"] = (time.perf_counter() - started) * 1000
    return result


async def phase(clients, state, concurrency, seconds):
    rng = random.Random(71 + state["size"])
    warmup = []
    for case in dict.fromkeys(CASES):
        warmup.append(await request(clients[0], case, state, rng))
    refused = await clients[0].get(f"/api/candidates/{state['foreign_candidate']}/profile")
    assert refused.status_code == 404, "Load fixture unexpectedly crossed a tenant boundary"
    started = time.perf_counter()
    deadline = started + seconds

    async def worker(index):
        samples = []
        rng = random.Random(state["size"] + index)
        while time.perf_counter() < deadline:
            samples.append(await request(clients[index], rng.choice(CASES), state, rng))
        return samples

    groups = await asyncio.gather(*(worker(i) for i in range(concurrency)))
    elapsed = time.perf_counter() - started
    samples = [row for group in groups for row in group]
    by_endpoint = defaultdict(list)
    for row in samples:
        by_endpoint[row["endpoint"]].append(row)
    return {
        "candidates": state["size"],
        "concurrency": concurrency,
        "window_seconds": seconds,
        "elapsed_including_drain_seconds": round(elapsed, 2),
        "warmup": warmup,
        "overall": summarize(samples, elapsed),
        "endpoints": {key: summarize(rows, elapsed) for key, rows in sorted(by_endpoint.items())},
    }


def sql_profile(db):
    return [
        dict(row)
        for row in db.execute(
            "select calls,round(total_exec_time::numeric,2) as total_ms,"
            " round(mean_exec_time::numeric,2) as mean_ms,rows,shared_blks_read,shared_blks_hit,"
            " temp_blks_written,left(query,1500) as query from pg_stat_statements"
            " where dbid=(select oid from pg_database where datname=current_database())"
            " and query not ilike '%%pg_stat_statements%%' order by total_exec_time desc limit 12"
        )
    ]


def wait_for_idle(db):
    """Separate phases after client timeouts; server-side queries may still be running."""
    started = time.perf_counter()
    quiet_since = None
    while time.perf_counter() - started < 60:
        active = db.execute(
            "select count(*) as n from pg_stat_activity where datname=current_database()"
            " and pid<>pg_backend_pid() and backend_type='client backend' and state<>'idle'"
        ).fetchone()["n"]
        if active:
            quiet_since = None
        elif quiet_since is None:
            quiet_since = time.perf_counter()
        elif time.perf_counter() - quiet_since >= 1:
            return round(time.perf_counter() - started, 2)
        time.sleep(0.1)
    raise RuntimeError("The isolated API did not drain outstanding database work in 60 seconds")


def write_results(path, report):
    (path / "results.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    lines = [
        "# openATS local API load test",
        "",
        f"Application commit: `{report['commit']}`.",
        "",
        "Client, API and PostgreSQL share one local host. "
        "Closed-loop clients issue requests without think time.",
        "One API process, production-mode sessions and row-level security; "
        "10 total pooled connections, including 2 reserved for authentication.",
        f"Expensive read concurrency: {report['api_database_limits']['DB_READ_CONCURRENCY']}.",
        f"Expensive read work memory: {report['api_database_limits']['DB_READ_WORK_MEM_MB']} MB "
        "per sort/hash operation.",
        "Background jobs, external providers, HTTPS, browser rendering "
        "and upload scanning are excluded.",
        f"SQL deadline: {report['statement_timeout_ms']} ms; "
        f"HTTP timeout: {report['request_timeout_seconds']} seconds.",
        "Targets are provisional: p95 <= 2,000 ms and errors < 1%. "
        "Short runs are diagnostic, not a capacity certification.",
        "",
        "| Candidates | Concurrency | Requests | Attempts/s | p50 ms | p95 ms | p99 ms | Errors |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for result in report["phases"]:
        s = result["overall"]
        lines.append(
            f"| {result['candidates']:,} | {result['concurrency']} | {s['requests']} "
            f"| {s['requests_per_second']} | {s['p50_ms']} | {s['p95_ms']} "
            f"| {s['p99_ms']} | {s['error_percent']}% |"
        )
    lines += [
        "",
        "Per-endpoint counts, warmups, HTTP statuses and SQL profiles are in `results.json`.",
        "SQL profiles include warmups. Percentiles include failed/timed-out attempts. "
        "Rarely sampled endpoints need longer dedicated runs.",
        "Cases with fewer than 20 samples do not provide a stable p95 estimate. "
        "Inspect their observed times and failures instead.",
    ]
    (path / "results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pg-bin", type=Path, default=ROOT / ".tools/postgres/pgsql/bin")
    parser.add_argument("--sizes", type=int, nargs="+", default=[1000, 10000, 50000])
    parser.add_argument("--clients", type=int, nargs="+", default=[1, 10, 25, 50])
    parser.add_argument(
        "--accounts", type=int, help="Keep a fixed user count across comparison runs"
    )
    parser.add_argument("--seconds", type=int, default=15)
    parser.add_argument("--jobs", type=int, default=20)
    parser.add_argument(
        "--account-role",
        choices=["mixed", "admin", "recruiter", "hiring_manager"],
        default="mixed",
        help="Measured callers' role; mixed is 1 hiring manager to 3 recruiters",
    )
    parser.add_argument("--read-concurrency", type=int, default=7)
    parser.add_argument("--read-work-mem-mb", type=int, default=16)
    parser.add_argument("--request-timeout", type=int, default=20)
    parser.add_argument("--statement-timeout-ms", type=int, default=10000)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    accounts = max(args.clients) if args.accounts is None else args.accounts
    if accounts < max(args.clients):
        parser.error("--accounts must be at least the largest --clients value")
    if (
        min(
            args.sizes
            + args.clients
            + [
                args.seconds,
                args.jobs,
                args.statement_timeout_ms,
                args.request_timeout,
                args.read_concurrency,
                args.read_work_mem_mb,
            ]
        )
        < 1
    ):
        parser.error("Sizes, clients, jobs, timeouts and duration must be positive")
    if args.read_work_mem_mb > 64:
        parser.error("--read-work-mem-mb must be between 1 and 64")
    path = (
        args.output
        or ROOT / ".runtime" / ("load-test-" + dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%SZ"))
    ).resolve()
    path.mkdir(parents=True, exist_ok=False)
    pg = args.pg_bin.resolve()
    suffix = ".exe" if os.name == "nt" else ""

    def exe(name):
        return str(pg / (name + suffix))

    for name in ("initdb", "pg_ctl"):
        if not Path(exe(name)).exists():
            raise SystemExit(f"Missing PostgreSQL tool: {name}")
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    data = path / "postgres"
    server_port, api_port = free_port(), free_port()
    while api_port == server_port:
        api_port = free_port()
    pg_options = (
        f"-p {server_port} -h 127.0.0.1 -c shared_buffers=128MB "
        "-c max_connections=100 -c shared_preload_libraries=pg_stat_statements "
        "-c track_io_timing=on"
    )
    if os.name != "nt":
        pg_options += " -c unix_socket_directories="
    dsn = f"postgresql://postgres@127.0.0.1:{server_port}/ats_load"
    env = {
        **os.environ,
        "DATABASE_URL": dsn,
        "DEBUG": "false",
        "HOST": "127.0.0.1",
        "PORT": str(api_port),
        "RUN_WORKER": "false",
        "RESUME_PARSER": "heuristic",
        "QUESTION_DRAFTING": "false",
        "FEEDBACK_SUMMARIES": "false",
        "INTERVIEW_TRANSCRIPTS": "false",
        "EMAIL_BACKEND": "disabled",
        "INBOUND_EMAIL_BACKEND": "disabled",
        "STORAGE_BACKEND": "filesystem",
        "STORAGE_ROOT": str(path / "documents"),
        "SECRET_KEY_FILE": str(path / "secret.key"),
        "PUBLIC_BASE_URL": f"http://127.0.0.1:{api_port}",
        "DB_POOL_MIN": "1",
        "DB_POOL_MAX": "10",
        "DB_POOL_TIMEOUT_SECONDS": "5",
        "DB_READ_CONCURRENCY": str(args.read_concurrency),
        "DB_READ_WORK_MEM_MB": str(args.read_work_mem_mb),
        "DB_READ_WAIT_SECONDS": "10",
        "DB_READ_MAX_WAITING": "100",
        "DB_AUTH_POOL_MAX": "2",
        "DB_POOL_MAX_WAITING": "100",
        "DB_STATEMENT_TIMEOUT_MS": str(args.statement_timeout_ms),
    }
    report = {
        "commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT).decode().strip(),
        "started_utc": dt.datetime.now(dt.UTC).isoformat(),
        "platform": platform.platform(),
        "logical_cpus": os.cpu_count(),
        "api_processes": 1,
        "db_pool_max": 10,
        "jobs": args.jobs,
        "accounts": accounts,
        "account_role": args.account_role,
        "statement_timeout_ms": args.statement_timeout_ms,
        "api_database_limits": {
            key: env[key]
            for key in (
                "DB_POOL_MIN",
                "DB_POOL_MAX",
                "DB_POOL_TIMEOUT_SECONDS",
                "DB_READ_CONCURRENCY",
                "DB_READ_WORK_MEM_MB",
                "DB_READ_WAIT_SECONDS",
                "DB_READ_MAX_WAITING",
                "DB_AUTH_POOL_MAX",
                "DB_POOL_MAX_WAITING",
                "DB_STATEMENT_TIMEOUT_MS",
            )
        },
        "request_timeout_seconds": args.request_timeout,
        "phases": [],
        "seed_seconds": {},
        "seed_counts": {},
        "completed": False,
        "harness_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "fixture_sha256": hashlib.sha256(
            (ROOT / "scripts/load_fixture.sql").read_bytes()
        ).hexdigest(),
        "source_sha256": {
            source.relative_to(ROOT).as_posix(): hashlib.sha256(source.read_bytes()).hexdigest()
            for source in sorted(
                [*(ROOT / "src").rglob("*.py"), *(ROOT / "db/migrations").glob("*.sql")]
            )
        },
    }
    started = False
    api = None
    try:
        subprocess.run(
            [
                exe("initdb"),
                "-D",
                str(data),
                "-U",
                "postgres",
                "-A",
                "trust",
                "--encoding",
                "UTF8",
                "--no-sync",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            creationflags=flags,
            timeout=90,
        )
        subprocess.run(
            [
                exe("pg_ctl"),
                "-D",
                str(data),
                "-l",
                str(path / "postgres.log"),
                "-o",
                pg_options,
                "-w",
                "start",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
            timeout=60,
        )
        started = True
        with psycopg.connect(dsn.rsplit("/", 1)[0] + "/postgres", autocommit=True) as admin:
            admin.execute("create database ats_load")
        subprocess.run(
            [sys.executable, str(ROOT / "db/migrate.py")],
            env=env,
            check=True,
            stdout=subprocess.DEVNULL,
            creationflags=flags,
            timeout=120,
        )
        with psycopg.connect(dsn, autocommit=True, row_factory=dict_row) as db:
            db.execute("create extension pg_stat_statements")
            password = uuid.uuid4().hex
            state = setup(db, accounts, args.jobs, password, args.account_role)
            with (path / "api.log").open("w", encoding="utf-8") as log:
                api_env = {
                    **env,
                    "DATABASE_URL": make_conninfo(
                        dsn, options=f"-c statement_timeout={args.statement_timeout_ms}"
                    ),
                }
                api = subprocess.Popen(
                    [sys.executable, "-m", "ats"],
                    cwd=ROOT,
                    env=api_env,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    creationflags=flags,
                )
                base = f"http://127.0.0.1:{api_port}"
                for _ in range(100):
                    if api.poll() is not None:
                        raise RuntimeError("API stopped; see api.log")
                    try:
                        if httpx.get(base + "/health", timeout=2).status_code == 200:
                            break
                    except httpx.HTTPError:
                        pass
                    time.sleep(0.2)
                else:
                    raise RuntimeError("API health check timed out")

                async def run():
                    clients = await clients_for(base, state, password, args.request_timeout)
                    try:
                        previous = 0
                        for size in sorted(set(args.sizes)):
                            report["seed_seconds"][str(size)] = seed(db, state, previous + 1, size)
                            count = db.execute(
                                "select count(*) as n from candidate where org_id=%s",
                                (state["org"],),
                            ).fetchone()["n"]
                            if count != size:
                                raise RuntimeError(
                                    f"Expected {size} seeded profiles, found {count}"
                                )
                            report["seed_counts"][str(size)] = count
                            previous = size
                            state["size"] = size
                            for concurrency in sorted(set(args.clients)):
                                wait_for_idle(db)
                                db.execute("select pg_stat_statements_reset()")
                                result = await phase(clients, state, concurrency, args.seconds)
                                result["post_phase_quiescence_seconds"] = wait_for_idle(db)
                                result["sql_profile"] = sql_profile(db)
                                report["phases"].append(result)
                                write_results(path, report)
                                print(
                                    json.dumps(
                                        {
                                            "candidates": size,
                                            "concurrency": concurrency,
                                            **result["overall"],
                                        }
                                    ),
                                    flush=True,
                                )
                    finally:
                        await asyncio.gather(*(client.aclose() for client in clients))

                asyncio.run(run())
        report["completed"] = True
        print("Results:", path / "results.md", flush=True)
    finally:
        report["finished_utc"] = dt.datetime.now(dt.UTC).isoformat()
        if api is not None:
            api.terminate()
            try:
                api.wait(timeout=10)
            except subprocess.TimeoutExpired:
                api.kill()
                api.wait(timeout=5)
        if started:
            subprocess.run(
                [exe("pg_ctl"), "-D", str(data), "-m", "fast", "-w", "stop"],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
                timeout=60,
            )
        write_results(path, report)


if __name__ == "__main__":
    main()
