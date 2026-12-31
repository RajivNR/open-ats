"""Set-based read policies retain the row-wise helpers' access rules."""

import asyncio
import uuid

import psycopg
import pytest
from test_search import _SyncConn

from ats.db import candidate_read_scope


@pytest.mark.parametrize(
    "role", ["owner", "admin", "recruiter", "hiring_manager", "interviewer", "limited"]
)
def test_read_sets_match_helpers_and_observe_revocation(conn, org, role):
    actor = conn.execute(
        "insert into app_user(email,full_name) values(%s,'Reader') returning id",
        (f"{uuid.uuid4()}@read.test",),
    ).fetchone()["id"]
    conn.execute(
        "insert into membership(org_id,user_id,role) values(%s,%s,%s)",
        (org["org"], actor, role),
    )
    conn.execute(
        "insert into job_team_member(org_id,job_id,user_id,role) values(%s,%s,%s,'observer')",
        (org["org"], org["job"], actor),
    )
    winner, loser = [
        conn.execute(
            "insert into candidate(org_id,first_name,created_by) values(%s,%s,%s) returning id",
            (org["org"], name, creator),
        ).fetchone()["id"]
        for name, creator in [("Winner", org["user"]), ("Alias", actor)]
    ]
    conn.execute(
        "insert into candidate_merge(org_id,winner_id,loser_id,merged_by,loser_snapshot)"
        " values(%s,%s,%s,%s,'{}')",
        (org["org"], winner, loser, org["user"]),
    )
    foreign = conn.execute(
        "insert into organization(name,slug) values('Foreign',%s) returning id",
        (uuid.uuid4().hex,),
    ).fetchone()["id"]
    foreign_candidate = conn.execute(
        "insert into candidate(org_id,first_name) values(%s,'Foreign') returning id", (foreign,)
    ).fetchone()["id"]
    conn.execute("select set_config('ats.org_id',%s,true)", (str(org["org"]),))
    conn.execute("select set_config('ats.user_id',%s,true)", (str(actor),))

    def compare():
        jobs = {r["id"] for r in conn.execute("select readable_job_ids() as id")}
        expected_jobs = {r["id"] for r in conn.execute("select id from job where can_view_job(id)")}
        candidates = {r["id"] for r in conn.execute("select readable_candidate_ids() as id")}
        expected_candidates = {
            r["id"] for r in conn.execute("select id from candidate where can_access_candidate(id)")
        }
        assert jobs == expected_jobs
        assert candidates == expected_candidates
        # Exercise the actual RLS policy too, including prepared-plan reuse.
        conn.execute("set local role ats_app")
        visible = {r["id"] for r in conn.execute("select id from candidate", prepare=True)}
        conn.execute("reset role")
        assert visible == candidates

        # The untrusted hint can narrow work but cannot grant another person's
        # or another tenant's profile, even with a reused prepared statement.
        for requested in (
            [org["candidate"]],
            [winner],
            [loser],
            [foreign_candidate],
            [],
            [winner, org["candidate"], foreign_candidate],
        ):
            family = {
                r["id"]
                for r in conn.execute(
                    "select unnest(candidate_family(id)) as id from unnest(%s::uuid[]) t(id)",
                    (requested,),
                )
            }
            conn.execute(
                "select set_config('ats.candidate_read_ids',%s,true)",
                ("{" + ",".join(map(str, requested)) + "}",),
            )
            scoped = {
                r["id"] for r in conn.execute("select readable_candidate_ids() as id", prepare=True)
            }
            assert scoped == candidates & family
            conn.execute("set local role ats_app")
            actual = {
                r["id"]
                for r in conn.execute(
                    "select id from candidate where id=any(%s::uuid[])",
                    (list(family),),
                    prepare=True,
                )
            }
            conn.execute("reset role")
            assert actual == scoped
        conn.execute("select set_config('ats.candidate_read_ids','',true)")

    compare()
    conn.execute("delete from job_team_member where user_id=%s", (actor,))
    compare()
    if role == "owner":
        conn.execute("update membership set role='owner' where user_id=%s", (org["user"],))
    conn.execute("update membership set is_active=false where user_id=%s", (actor,))
    compare()
    assert conn.execute("select count(*) as n from readable_candidate_ids()").fetchone()["n"] == 0


def test_candidate_scope_restores_nested_reads_and_errors(conn):
    outer, inner = uuid.uuid4(), uuid.uuid4()

    def current():
        return conn.execute(
            "select current_setting('ats.candidate_read_ids',true) as ids"
        ).fetchone()["ids"]

    async def scenario():
        db = _SyncConn(conn)
        async with candidate_read_scope(db, [outer]):
            assert current() == "{" + str(outer) + "}"
            with pytest.raises(ValueError):
                async with candidate_read_scope(db, [inner]):
                    assert current() == "{" + str(inner) + "}"
                    raise ValueError("Failed profile validation")
            assert current() == "{" + str(outer) + "}"
        assert current() in (None, "")

        # A SQL failure must retain its original error, and rollback must
        # remove the hint before this connection can serve another read.
        with pytest.raises(psycopg.errors.DivisionByZero):
            with conn.transaction():
                async with candidate_read_scope(db, [inner]):
                    conn.execute("select 1/0")
        assert current() in (None, "")

    asyncio.run(scenario())


def test_prepared_tenant_checks_follow_each_execution_identity(conn, org):
    foreign_org = conn.execute(
        "insert into organization(name,slug) values('Other tenant',%s) returning id",
        (uuid.uuid4().hex,),
    ).fetchone()["id"]
    conn.execute(
        "insert into membership(org_id,user_id,role) values(%s,%s,'admin')",
        (foreign_org, org["user"]),
    )
    foreign_candidate = conn.execute(
        "insert into candidate(org_id,first_name) values(%s,'Other') returning id",
        (foreign_org,),
    ).fetchone()["id"]
    conn.execute("set local role ats_app")
    conn.execute("set local plan_cache_mode=force_generic_plan")
    try:
        for _ in range(7):
            for tenant, user, expected in (
                (org["org"], org["user"], {org["candidate"]}),
                (foreign_org, org["user"], {foreign_candidate}),
                (org["org"], uuid.uuid4(), set()),
                (None, None, set()),
            ):
                conn.execute(
                    "select set_config('ats.org_id',%s,true),set_config('ats.user_id',%s,true)",
                    (str(tenant) if tenant else "", str(user) if user else ""),
                )
                assert {
                    row["id"] for row in conn.execute("select id from candidate", prepare=True)
                } == expected
    finally:
        conn.execute("reset role")


@pytest.mark.parametrize(
    ("role", "active", "reads_all"),
    [
        ("owner", True, True),
        ("admin", True, True),
        ("admin", False, False),
        ("recruiter", True, False),
        ("hiring_manager", True, False),
        ("interviewer", True, False),
    ],
)
def test_only_active_owners_and_admins_skip_the_visibility_set(conn, org, role, active, reads_all):
    actor = conn.execute(
        "insert into app_user(email,full_name) values(%s,'Reader') returning id",
        (f"{uuid.uuid4()}@read.test",),
    ).fetchone()["id"]
    conn.execute(
        "insert into membership(org_id,user_id,role,is_active) values(%s,%s,%s,%s)",
        (org["org"], actor, role, active),
    )
    hidden = conn.execute(
        "insert into candidate(org_id,first_name,created_by) values(%s,'Hidden',%s) returning id",
        (org["org"], org["user"]),
    ).fetchone()["id"]
    conn.execute(
        "insert into candidate_email(org_id,candidate_id,email) values(%s,%s,%s)",
        (org["org"], hidden, f"{uuid.uuid4().hex}@hidden.test"),
    )
    conn.execute("select set_config('ats.org_id',%s,true)", (str(org["org"]),))
    conn.execute("select set_config('ats.user_id',%s,true)", (str(actor),))
    assert conn.execute("select reads_all_candidates() as v").fetchone()["v"] is reads_all

    conn.execute("set local role ats_app")
    profile = conn.execute("select count(*) as n from candidate where id=%s", (hidden,)).fetchone()
    emails = conn.execute(
        "select count(*) as n from candidate_email where candidate_id=%s", (hidden,)
    ).fetchone()
    conn.execute("reset role")
    # Nobody but an owner or administrator was given this candidate.
    assert profile["n"] == emails["n"] == (1 if reads_all else 0)
