"""The demo-people seed keeps working as the schema changes, and never adds anyone twice."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import psycopg
from conftest import scratch_database

DB = Path(__file__).parents[1]


def run(script: str, url: str, *args: str) -> str:
    result = subprocess.run(
        [sys.executable, str(DB / script), *args],
        env={**os.environ, "DATABASE_URL": url},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_demo_people_are_added_once_with_full_profiles():
    with scratch_database() as url:
        run("seed_dev.py", url)
        first = run("seed_demo_people.py", url, "--count", "12")
        again = run("seed_demo_people.py", url, "--count", "12")
        assert "12 added, 0 already there" in first
        assert "0 added, 12 already there" in again
        assert "referrals   0 added" in again
        assert "hires       0 added" in again
        assert "interviews  0 booked" in again
        assert "pools       0 agreed to be kept on file, 0 added to pools" in again

        with psycopg.connect(url) as conn:
            people = conn.execute(
                "select count(*) from candidate_email where email like %s", ("%@demo.example.test",)
            ).fetchone()
            profiles = conn.execute(
                """
                select count(*) from candidate c
                 where exists (select 1 from candidate_work_experience w
                                where w.candidate_id = c.id)
                   and exists (select 1 from candidate_education e where e.candidate_id = c.id)
                   and exists (select 1 from candidate_skill s where s.candidate_id = c.id)
                """
            ).fetchone()
            referrals = conn.execute(
                "select count(*), bool_and(r.candidate_agreed),"
                " bool_and(r.application_id is not null) from referral r"
                " join candidate_email e on e.candidate_id = r.candidate_id"
                " where e.email like %s",
                ("%@demo.example.test",),
            ).fetchone()
            published = conn.execute(
                "select count(*) from job_posting p join job j on j.id = p.job_id"
                " where j.reference like 'DEMO-%%' and p.status = 'published'"
            ).fetchone()
            pooled = conn.execute(
                "select count(*), bool_and(has_consent(m.candidate_id, 'talent_pool')),"
                " (select count(*) from talent_pool) from talent_pool_member m"
            ).fetchone()
        assert people is not None and people[0] == 12
        assert profiles is not None and profiles[0] == 12
        assert published is not None and published[0] == 4
        assert referrals is not None
        assert f"referrals   {referrals[0]} added" in first
        assert referrals[0] > 0 and referrals[1] and referrals[2]
        # Everyone in a pool agreed to be kept on file, which is the whole rule.
        # A small workspace can leave a pool empty; the three pools still exist.
        assert pooled is not None and pooled[0] > 0 and pooled[1] and pooled[2] == 3


def test_it_refuses_to_run_before_the_development_seed():
    with scratch_database() as url:
        result = subprocess.run(
            [sys.executable, str(DB / "seed_demo_people.py")],
            env={**os.environ, "DATABASE_URL": url},
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 1
        assert "Run db/seed_dev.py first." in result.stderr
