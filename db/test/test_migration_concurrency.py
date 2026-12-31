"""Replica startup must serialize migrations, including the initial tracking table."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from conftest import scratch_database


def test_two_migration_runners_apply_each_file_once(tmp_path):
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "0001_concurrent.sql").write_text(
        "select pg_sleep(1); create table migration_concurrency_probe(id integer);",
        encoding="utf-8",
    )
    runner = Path(__file__).resolve().parents[1] / "migrate.py"
    code = (
        "import importlib.util, pathlib, sys; "
        "spec=importlib.util.spec_from_file_location('migration_runner',sys.argv[1]); "
        "module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module); "
        "module.MIGRATIONS=pathlib.Path(sys.argv[2]); "
        "sys.argv=['migrate.py']; raise SystemExit(module.main())"
    )
    with scratch_database() as dsn:
        env = {**os.environ, "DATABASE_URL": dsn}
        processes = [
            subprocess.Popen(
                [sys.executable, "-c", code, str(runner), str(migrations)],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            for _ in range(2)
        ]
        try:
            results = [process.communicate(timeout=30) for process in processes]
            assert [process.returncode for process in processes] == [0, 0], results
            output = "\n".join(stdout for stdout, _ in results)
            assert output.count("applied  0001_concurrent.sql") == 1
            assert output.count("up to date") == 1
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                    process.communicate()
