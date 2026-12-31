"""A sourcer fills the top of the funnel and decides nothing (0144, 0145).

What a sourcer may do comes from the hiring team, not from their account: the
tests below give them the most modest account role there is and still expect
sourcing to work on the roles they were given, and to fail everywhere else.
"""

from __future__ import annotations

from contextlib import contextmanager

import psycopg
import pytest
from test_http import add_member
from test_http import http as http
from test_overview import apply_as


@contextmanager
def acting(db, data, user):
    """Drop to ats_app with a tenant and user, exactly as the API does.

    The `db` fixture connects as the owner and so bypasses row-level security,
    which is useless for testing who may do what. Writes made inside the block
    stay, so the owner can read them back afterwards.
    """
    db.execute(
        "select set_config('ats.org_id',%s,false), set_config('ats.user_id',%s,false)",
        (str(data["org"]), str(user)),
    )
    db.execute('set role "ats_app"')
    try:
        yield db
    finally:
        db.execute("reset role")


def sourcer(db, data, name="Sam", role_on_job="sourcer", job=None):
    """A member with no account privileges, put on a job's team as a sourcer."""
    email = f"{name.lower()}-{data['slug']}@example.test"
    user = add_member(db, data["org"], "interviewer", email, full_name=name)
    if role_on_job:
        db.execute(
            "insert into job_team_member (org_id, job_id, user_id, role)"
            " values (%s,%s,%s,%s)",
            (data["org"], job or data["job"], user, role_on_job),
        )
    return user


def source(db, job, **fields):
    values = {
        "first_name": "Grace", "last_name": "Hopper", "email": "grace.sourced@example.test",
        "phone": None, "linkedin_url": None, "note": None, **fields,
    }
    return db.execute(
        "select * from source_candidate(%s,%s,%s,%s,%s,%s,%s)",
        (job, values["first_name"], values["last_name"], values["email"],
         values["phone"], values["linkedin_url"], values["note"]),
    ).fetchone()


def test_a_sourcer_introduces_someone_to_a_role_they_were_given(http):
    client, db, data = http
    sam = sourcer(db, data)
    with acting(db, data, sam):
        offered = db.execute("select * from sourceable_jobs()").fetchall()
        assert [row["job_id"] for row in offered] == [data["job"]]
        found = source(db, data["job"], note="Wrote the first compiler.",
                       phone="+44 20 7946 0000")
        assert found["out_already_on_role"] is False and found["out_known_before"] is False

    row = db.execute(
        "select cs.kind::text as source, a.status::text as status, c.created_by,"
        "       d.actor_user_id, (select body_md from note n where n.application_id = a.id) as note"
        "  from application a join candidate c on c.id = a.candidate_id"
        "  left join candidate_source cs on cs.id = a.source_id"
        "  join decision d on d.application_id = a.id and d.decision_type = 'apply'"
        " where a.id = %s",
        (found["out_application_id"],),
    ).fetchone()
    assert row["source"] == "sourced" and row["status"] == "active"
    assert row["created_by"] == sam and row["actor_user_id"] == sam
    assert row["note"] == "Wrote the first compiler."
    assert db.execute(
        "select phone from candidate_phone where candidate_id=%s", (found["out_candidate_id"],)
    ).fetchone()["phone"] == "+44 20 7946 0000"


def test_someone_already_on_the_role_is_left_exactly_as_they_are(http):
    client, db, data = http
    application = apply_as(client, data, "Ada", "ada.sourced@example.test")
    sam = sourcer(db, data)
    with acting(db, data, sam):
        found = source(db, data["job"], first_name="Ada", last_name="Lovelace",
                       email="ada.sourced@example.test", note="Should not be added")
    assert found["out_already_on_role"] is True and found["out_known_before"] is True
    assert str(found["out_application_id"]) == str(application)
    assert db.execute(
        "select count(*) as n from application where job_id=%s", (data["job"],)
    ).fetchone()["n"] == 1
    # No note on a person somebody else is already working.
    assert db.execute(
        "select count(*) as n from note where application_id=%s", (application,)
    ).fetchone()["n"] == 0


def test_sourcing_is_refused_for_a_role_they_are_not_on(http):
    client, db, data = http
    other = db.execute(
        "insert into job(org_id,reference,title,status,created_by)"
        " values(%s,'OTHER','Chief of Staff','open',%s) returning id",
        (data["org"], data["user"]),
    ).fetchone()["id"]
    sam = sourcer(db, data)
    with acting(db, data, sam):
        rows = db.execute("select * from sourceable_jobs()").fetchall()
        assert [row["job_id"] for row in rows] == [data["job"]]
        with pytest.raises(
            psycopg.errors.InsufficientPrivilege, match="not sourcing for that role"
        ):
            source(db, other)


def test_a_closed_role_can_no_longer_be_sourced_for(http):
    client, db, data = http
    sam = sourcer(db, data)
    db.execute("update job set status='closed', closed_at=now() where id=%s", (data["job"],))
    with acting(db, data, sam):
        assert db.execute("select * from sourceable_jobs()").fetchall() == []
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            source(db, data["job"])


def test_a_sourcer_decides_nothing_and_manages_nothing(http):
    client, db, data = http
    sam = sourcer(db, data)
    stage = db.execute(
        "select id from job_stage where job_id=%s and not is_terminal order by position offset 1"
        " limit 1",
        (data["job"],),
    ).fetchone()["id"]
    with acting(db, data, sam):
        found = source(db, data["job"])
        # The arrival is theirs; everything after it belongs to the hiring team.
        assert db.execute(
            "select can_manage_job(%s) as ok", (data["job"],)
        ).fetchone()["ok"] is False
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute(
                "insert into decision (org_id, application_id, decision_type, to_stage_id,"
                " actor_kind, actor_user_id) values (%s,%s,'advance',%s,'user',%s)",
                (data["org"], found["out_application_id"], stage, sam),
            )
        # Nor may they edit the record once it exists.
        assert db.execute(
            "select can_access_candidate(%s, true) as ok", (found["out_candidate_id"],)
        ).fetchone()["ok"] is False


def test_sourcing_grants_outreach_and_only_a_sourcer_gets_it(http):
    client, db, data = http
    sam = sourcer(db, data)
    quiet = sourcer(db, data, name="Quinn", role_on_job="interviewer")

    with acting(db, data, sam):
        assert db.execute("select can_run_outreach() as ok").fetchone()["ok"] is True
        assert db.execute("select is_sourcer() as ok").fetchone()["ok"] is True

    with acting(db, data, quiet):
        assert db.execute("select can_run_outreach() as ok").fetchone()["ok"] is False
        assert db.execute("select is_sourcer() as ok").fetchone()["ok"] is False


def test_the_api_puts_a_sourcer_on_the_team_and_lets_them_source(http):
    """The whole path through HTTP: an admin adds a sourcer, the sourcer sees
    only that role and puts someone forward, and can take nothing further."""
    from test_http import login, switch_user

    client, db, data = http
    login(client, data)
    email = f"sasha-{data['slug']}@example.test"
    sasha = add_member(db, data["org"], "interviewer", email, full_name="Sasha Sourcer")

    added = client.post(
        f"/api/jobs/{data['job']}/team", json={"user_id": str(sasha), "role": "sourcer"}
    )
    assert added.status_code == 200, added.text
    assert any("sourcer" in m["roles"] for m in added.json()["members"])

    switch_user(client, email)
    jobs = client.get("/api/sourcing/jobs")
    assert jobs.status_code == 200 and [j["job_id"] for j in jobs.json()] == [str(data["job"])]
    sourced = client.post("/api/sourcing", json={
        "job_id": str(data["job"]), "first_name": "Grace", "last_name": "Hopper",
        "email": "Grace.API@example.test", "linkedin_url": "linkedin.com/in/grace",
        "note": "Wrote the first compiler.",
    })
    assert sourced.status_code == 201, sourced.text
    assert sourced.json()["already_on_role"] is False

    again = client.post("/api/sourcing", json={
        "job_id": str(data["job"]), "first_name": "Grace", "last_name": "Hopper",
        "email": "grace.api@example.test",
    })
    assert again.status_code == 201 and again.json()["already_on_role"] is True

    bad_link = client.post("/api/sourcing", json={
        "job_id": str(data["job"]), "first_name": "A", "last_name": "B",
        "email": "a@example.test", "linkedin_url": "javascript:alert(1)",
    })
    assert bad_link.status_code == 422

    switch_user(client, data["email"])
    removed = client.delete(f"/api/jobs/{data['job']}/team/{sasha}?role=sourcer")
    assert removed.status_code == 200, removed.text
    switch_user(client, email)
    assert client.get("/api/sourcing/jobs").json() == []
    refused = client.post("/api/sourcing", json={
        "job_id": str(data["job"]), "first_name": "Ada", "last_name": "Lovelace",
        "email": "ada.api@example.test",
    })
    assert refused.status_code == 403
