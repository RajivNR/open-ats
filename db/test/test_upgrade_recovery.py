"""Populated upgrades and real pg_dump/pg_restore onto a fresh PostgreSQL server.

ATS_TEST_PG_BIN can name PostgreSQL's bin directory. The tests never restore over
the database in DATABASE_URL: every source and destination is created for the test.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import os
import shutil
import socket
import subprocess
import sys
import tarfile
import uuid
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote

import psycopg
import pytest
from conftest import _with_database
from fastapi.testclient import TestClient
from psycopg.rows import dict_row
from test_http import PASSWORD

from ats.config import settings
from ats.core import installation_keys, sealing, two_factor
from ats.core.auth import hash_password
from ats.core.email_config import remember_site_address
from ats.core.storage import content_key

ROOT = Path(__file__).resolve().parents[2]
CV = b"Ada Recovery\nada.recovery@example.test\nPython and PostgreSQL\n"
TOTP_SECRET = "JBSWY3DPEHPK3PXP"


@pytest.fixture(autouse=True)
def clear_installation_caches():
    yield
    settings.cache_clear()
    installation_keys._installation_key.cache_clear()
    remember_site_address("")


@pytest.fixture
def pg_tools():
    configured = os.environ.get("ATS_TEST_PG_BIN")
    candidates = (
        [Path(configured)]
        if configured
        else [
            ROOT / ".tools/postgres/pgsql/bin",
            Path("/usr/lib/postgresql/16/bin"),
        ]
    )
    suffix = ".exe" if os.name == "nt" else ""
    names = ("pg_dump", "pg_restore", "initdb", "pg_ctl")
    for folder in candidates:
        if all((folder / (name + suffix)).exists() for name in names):
            return {name: str(folder / (name + suffix)) for name in names}
    if configured:
        pytest.fail("ATS_TEST_PG_BIN must contain pg_dump, pg_restore, initdb and pg_ctl")
    found = {name: shutil.which(name) for name in names}
    if all(found.values()):
        return found
    pytest.skip("Install PostgreSQL server/client tools or set ATS_TEST_PG_BIN")


@pytest.fixture
def fresh_server(tmp_path, pg_tools):
    if not os.environ.get("DATABASE_URL"):
        pytest.skip("DATABASE_URL is not set")
    folder = tmp_path / "fresh-postgres"
    # Dumps preserve object owners. Match the source login (ats in CI), rather
    # than assuming every installation was initialized with a postgres role.
    with psycopg.connect(os.environ["DATABASE_URL"]) as source:
        administrator = source.execute("select current_user").fetchone()[0]
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    initialized = subprocess.run(
        [
            pg_tools["initdb"],
            "-D",
            str(folder),
            "-U",
            administrator,
            "-A",
            "trust",
            "--encoding",
            "UTF8",
            "--no-sync",
        ],
        capture_output=True,
        creationflags=flags,
        timeout=60,
    )
    assert initialized.returncode == 0, initialized.stderr.decode(errors="replace")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    command = [pg_tools["pg_ctl"], "-D", str(folder)]
    options = f"-p {port} -h 127.0.0.1 -c max_connections=40 -c shared_buffers=32MB"
    # Test connections use TCP; Linux runners cannot write distro socket directories.
    options += " -c unix_socket_directories="
    started = subprocess.run(
        [
            *command,
            "-l",
            str(tmp_path / "fresh-postgres.log"),
            "-o",
            options,
            "-w",
            "start",
        ],
        # On Windows a detached postmaster can inherit pipe handles even with
        # pg_ctl -l; waiting for captured output then waits for the server to exit.
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
        timeout=60,
    )
    assert started.returncode == 0, (tmp_path / "fresh-postgres.log").read_text(errors="replace")
    try:
        yield f"postgresql://{quote(administrator, safe='')}@127.0.0.1:{port}/postgres"
    finally:
        subprocess.run(
            [*command, "-m", "fast", "-w", "stop"],
            check=True,
            capture_output=True,
            creationflags=flags,
            timeout=60,
        )


@contextmanager
def empty_database(base=None):
    base = base or os.environ.get("DATABASE_URL")
    if not base:
        pytest.skip("DATABASE_URL is not set")
    name = "ats_recovery_" + uuid.uuid4().hex
    with psycopg.connect(base, autocommit=True) as admin:
        admin.execute(f'create database "{name}"')
    try:
        yield _with_database(base, name)
    finally:
        with psycopg.connect(base, autocommit=True) as admin:
            admin.execute(f'drop database "{name}" with (force)')


def migrate(dsn, runner=ROOT / "db/migrate.py", *, succeeds=True):
    result = subprocess.run(
        [sys.executable, str(runner)],
        env={**os.environ, "DATABASE_URL": dsn},
        capture_output=True,
        timeout=120,
    )
    if succeeds:
        assert result.returncode == 0, result.stderr.decode(errors="replace")
    else:
        assert result.returncode != 0
    return result


def historical_runner(tmp_path, through=None):
    folder = tmp_path / "historical"
    folder.mkdir()
    shutil.copy2(ROOT / "db/migrate.py", folder / "migrate.py")
    migrations = folder / "migrations"
    migrations.mkdir()
    for path in (ROOT / "db/migrations").glob("*.sql"):
        if through is None or int(path.name[:4]) <= through:
            shutil.copy2(path, migrations / path.name)
    return folder / "migrate.py"


def configure(monkeypatch, dsn, data):
    for key, value in {
        "DATABASE_URL": dsn,
        "STORAGE_BACKEND": "filesystem",
        "STORAGE_ROOT": str(data / "documents"),
        "SECRET_KEY_FILE": str(data / "secret.key"),
        "EMAIL_SECRET_KEYS": "",
        "CALENDAR_TOKEN_KEYS": "",
        "TWO_FACTOR_SECRET_KEYS": "",
        "TRANSCRIPTION_SECRET_KEYS": "",
        "PUBLIC_BASE_URL": "https://ats.example.test",
        "RUN_WORKER": "false",
        "EMAIL_BACKEND": "disabled",
    }.items():
        monkeypatch.setenv(key, value)
    settings.cache_clear()
    installation_keys._installation_key.cache_clear()
    remember_site_address("")


def seed(db, data):
    org = db.execute(
        "insert into organization(name,slug) values('Recovery','recovery') returning id"
    ).fetchone()["id"]
    users = []
    for email in ("owner.recovery@example.test", "mfa.recovery@example.test"):
        user = db.execute(
            "insert into app_user(email,full_name) values(%s,'Recovery Owner') returning id",
            (email,),
        ).fetchone()["id"]
        users.append(user)
        db.execute("insert into membership(org_id,user_id,role) values(%s,%s,'admin')", (org, user))
        db.execute(
            "insert into user_credential(user_id,kind,secret) values(%s,'password',%s)",
            (user, hash_password(PASSWORD)),
        )
    db.execute("select install_org_defaults(%s)", (org,))
    job = db.execute(
        "insert into job(org_id,reference,title,status,created_by)"
        " values(%s,'RECOVERY','Engineer','open',%s) returning id",
        (org, users[0]),
    ).fetchone()["id"]
    stage = db.execute(
        "select id from job_stage where job_id=%s order by position limit 1", (job,)
    ).fetchone()["id"]
    candidate = db.execute(
        "insert into candidate(org_id,first_name,last_name)"
        " values(%s,'Ada','Recovery') returning id",
        (org,),
    ).fetchone()["id"]
    application = db.execute(
        "insert into application(org_id,candidate_id,job_id) values(%s,%s,%s) returning id",
        (org, candidate, job),
    ).fetchone()["id"]
    db.execute(
        "insert into decision(org_id,application_id,decision_type,to_stage_id,"
        " actor_kind,actor_user_id)"
        " values(%s,%s,'apply',%s,'user',%s)",
        (org, application, stage, users[0]),
    )
    interview = db.execute(
        "insert into interview(org_id,application_id,kind,title,status,"
        " scheduled_start,scheduled_end)"
        " values(%s,%s,'technical','Future interview','scheduled',now()+interval '3 days',"
        " now()+interval '3 days 1 hour') returning id",
        (org, application),
    ).fetchone()["id"]
    reason = db.execute(
        "select id from reason_code where org_id=%s and category='withdrawal'"
        " and not requires_note order by code limit 1",
        (org,),
    ).fetchone()["id"]
    db.execute(
        "insert into decision(org_id,application_id,decision_type,from_stage_id,reason_code_id,"
        " actor_kind,actor_user_id) values(%s,%s,'withdraw',%s,%s,'user',%s)",
        (org, application, stage, reason, users[0]),
    )
    referral = db.execute(
        "insert into referral(org_id,candidate_id,job_id,application_id,referred_by,"
        " candidate_name,candidate_agreed) values(%s,%s,%s,%s,%s,'Ada Recovery',true) returning id",
        (org, candidate, job, application, users[0]),
    ).fetchone()["id"]
    digest = hashlib.sha256(CV).hexdigest()
    storage_key = content_key(str(org), digest, "cv.txt")
    file = data / "documents" / storage_key
    file.parent.mkdir(parents=True)
    file.write_bytes(CV)
    document = db.execute(
        "insert into document(org_id,candidate_id,kind,filename,storage_key,mime_type,byte_size,"
        " checksum_sha256,uploaded_by) values(%s,%s,'resume','cv.txt',%s,'text/plain',%s,%s,%s)"
        " returning id",
        (org, candidate, storage_key, len(CV), digest, users[0]),
    ).fetchone()["id"]
    values = {
        "email": "invented-mail-password",
        "calendar": "invented-refresh-token",
        "two-factor": TOTP_SECRET,
        "transcription": "invented-transcription-token",
    }
    encrypted = {
        purpose: sealing.seal(value, installation_keys.keys("", purpose), purpose)
        for purpose, value in values.items()
    }
    db.execute(
        "insert into email_setting(org_id,smtp_host,smtp_password_sealed)"
        " values(%s,'smtp.example.test',%s)",
        (org, encrypted["email"]),
    )
    db.execute(
        "insert into calendar_connection(org_id,user_id,provider,account_email,scopes,"
        " refresh_token_ct)"
        " values(%s,%s,'google','calendar@example.test','calendar.readonly',%s)",
        (org, users[0], encrypted["calendar"]),
    )
    db.execute(
        "insert into user_totp(user_id,secret_ct,confirmed_at) values(%s,%s,now())",
        (users[1], encrypted["two-factor"]),
    )
    db.execute(
        "insert into transcription_setting(org_id,api_key_sealed) values(%s,%s)",
        (org, encrypted["transcription"]),
    )
    return {
        "org": org,
        "users": users,
        "candidate": candidate,
        "application": application,
        "interview": interview,
        "referral": referral,
        "document": document,
        "storage_key": storage_key,
        "values": values,
    }


@pytest.mark.parametrize("through", [99, None], ids=["pending-migrations", "same-schema-upgrade"])
def test_populated_upgrade_and_backup_restore_preserve_data_files_and_secrets(
    tmp_path,
    monkeypatch,
    pg_tools,
    fresh_server,
    through,
):
    source_data = tmp_path / "source-data"
    destination_data = tmp_path / "restored-data"
    runner = historical_runner(tmp_path, through)
    with empty_database() as source, empty_database(fresh_server) as destination:
        configure(monkeypatch, source, source_data)
        migrate(source, runner)
        with psycopg.connect(source, autocommit=True, row_factory=dict_row) as db:
            state = seed(db, source_data)
            before = db.execute("select * from decision order by id").fetchall()
            if through == 99:
                assert (
                    db.execute("select status from interview").fetchone()["status"] == "scheduled"
                )
            else:
                # Existing progress must not cause old referral news to be sent after a restore.
                db.execute("select referral_updates('https://ats.example.test',100)")
            migrate(source)
            assert b"up to date" in migrate(source).stdout
            assert db.execute("select * from decision order by id").fetchall() == before
            assert db.execute("select status from interview").fetchone()["status"] == "cancelled"
            marker = db.execute("select status from referral_update").fetchall()
            assert marker == [{"status": "not_progressing"}]
            assert (
                db.execute(
                    "select referral_updates('https://ats.example.test',100) as n"
                ).fetchone()["n"]
                == 0
            )
            counts = {
                table: db.execute(f"select count(*) as n from {table}").fetchone()["n"]
                for table in ("candidate", "application", "decision", "document", "referral_update")
            }
        backup = tmp_path / "backup"
        backup.mkdir()
        dump = backup / "database.dump"
        subprocess.run(
            [pg_tools["pg_dump"], "--dbname", source, "--format=custom", "--file", str(dump)],
            check=True,
        )
        subprocess.run(
            [pg_tools["pg_restore"], "--list", str(dump)], check=True, stdout=subprocess.DEVNULL
        )
        with tarfile.open(backup / "files.tar.gz", "w:gz") as archive:
            archive.add(source_data, arcname=".")
        # A genuine state change after the snapshot must not appear in recovery.
        with psycopg.connect(source, autocommit=True) as db:
            db.execute(
                "insert into candidate(org_id,first_name,last_name) values(%s,'After','Backup')",
                (state["org"],),
            )
        (source_data / "documents" / state["storage_key"]).write_bytes(b"changed after backup")
        # Cluster roles are not in pg_dump. Match restore.sh's fresh-server bootstrap.
        with psycopg.connect(destination, autocommit=True) as db:
            assert not db.execute("select 1 from pg_roles where rolname='ats_app'").fetchone()
            db.execute("create role ats_app nologin")
        subprocess.run(
            [pg_tools["pg_restore"], "--dbname", destination, "--exit-on-error", str(dump)],
            check=True,
        )
        with tarfile.open(backup / "files.tar.gz", "r:gz") as archive:
            archive.extractall(destination_data, filter="data")
        assert (destination_data / "secret.key").read_bytes() == (
            source_data / "secret.key"
        ).read_bytes()
        configure(monkeypatch, destination, destination_data)
        assert b"up to date" in migrate(destination).stdout
        with psycopg.connect(destination, autocommit=True, row_factory=dict_row) as db:
            for table, count in counts.items():
                assert db.execute(f"select count(*) as n from {table}").fetchone()["n"] == count
            assert db.execute("select * from decision order by id").fetchall() == before
            encrypted = {
                "email": db.execute(
                    "select smtp_password_sealed as value from email_setting"
                ).fetchone()["value"],
                "calendar": db.execute(
                    "select refresh_token_ct as value from calendar_connection"
                ).fetchone()["value"],
                "two-factor": db.execute("select secret_ct as value from user_totp").fetchone()[
                    "value"
                ],
                "transcription": db.execute(
                    "select api_key_sealed as value from transcription_setting"
                ).fetchone()["value"],
            }
            for purpose, value in encrypted.items():
                assert (
                    sealing.unseal(value, installation_keys.keys("", purpose), purpose)
                    == state["values"][purpose]
                )
            with db.transaction():
                db.execute("set local role ats_app")
                db.execute(
                    "select set_config('ats.org_id',%s,true),set_config('ats.user_id',%s,true)",
                    (str(state["org"]), str(state["users"][0])),
                )
                assert db.execute(
                    "select id from candidate where id=%s", (state["candidate"],)
                ).fetchone()
                with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
                    db.execute("select smtp_password_sealed from email_setting")
        from ats.api.main import app

        with TestClient(
            app,
            base_url="https://testserver",
            client=("127.0.0.1", 50000),
            backend_options={"loop_factory": asyncio.SelectorEventLoop},
        ) as client:
            assert (
                client.post(
                    "/api/auth/login",
                    json={"email": "owner.recovery@example.test", "password": PASSWORD},
                ).status_code
                == 200
            )
            assert client.get(f"/api/candidates/{state['candidate']}/profile").status_code == 200
            cv = client.get(
                f"/api/candidates/{state['candidate']}/documents/{state['document']}/download"
            )
            assert cv.status_code == 200 and cv.content == CV
            client.post("/api/auth/logout")
            pending = client.post(
                "/api/auth/login", json={"email": "mfa.recovery@example.test", "password": PASSWORD}
            )
            assert (
                pending.status_code == 401
                and pending.json()["detail"]["code"] == "two_factor_required"
            )
            code = two_factor.code_for(
                TOTP_SECRET, int(dt.datetime.now(dt.UTC).timestamp() // two_factor.STEP_SECONDS)
            )
            assert client.post("/api/auth/login/two-factor", json={"code": code}).status_code == 200
        # A lost key must fail decryption, never silently produce plausible credentials.
        key_file = destination_data / "secret.key"
        original = key_file.read_bytes()
        key_file.unlink()
        installation_keys._installation_key.cache_clear()
        for purpose, value in encrypted.items():
            with pytest.raises(sealing.CannotOpen):
                sealing.unseal(value, installation_keys.keys("", purpose), purpose)
        key_file.write_bytes(original)
    settings.cache_clear()
    installation_keys._installation_key.cache_clear()
    remember_site_address("")


def test_failed_migration_rolls_back_then_resumes_and_applied_files_are_immutable(tmp_path):
    runner = historical_runner(tmp_path)
    with empty_database() as dsn:
        migrate(dsn, runner)
        pending = runner.parent / "migrations/9999_recovery_probe.sql"
        pending.write_text("create table recovery_probe(id integer); select 1/0;", encoding="utf-8")
        migrate(dsn, runner, succeeds=False)
        with psycopg.connect(dsn, autocommit=True) as db:
            assert db.execute("select to_regclass('recovery_probe')").fetchone()[0] is None
            assert not db.execute(
                "select 1 from schema_migration where filename=%s", (pending.name,)
            ).fetchone()
        pending.write_text("create table recovery_probe(id integer);", encoding="utf-8")
        migrate(dsn, runner)
        assert b"up to date" in migrate(dsn, runner).stdout
        pending.write_text("create table recovery_probe(id text);", encoding="utf-8")
        refused = migrate(dsn, runner, succeeds=False)
        assert b"has changed since it was applied" in refused.stderr
        with psycopg.connect(dsn) as db:
            assert (
                db.execute(
                    "select data_type from information_schema.columns"
                    " where table_name='recovery_probe' and column_name='id'"
                ).fetchone()[0]
                == "integer"
            )
