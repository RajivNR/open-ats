"""The interview question bank: who may edit it, and what it refuses to forget."""

from __future__ import annotations

import uuid
from contextlib import contextmanager

import psycopg
import pytest
from conftest import one


@contextmanager
def acting_as(conn, org_id, user_id):
    """Drop to ats_app with a tenant and user, undone when the block exits."""
    with conn.transaction(force_rollback=True):
        conn.execute('set local role "ats_app"')
        conn.execute(
            "select set_config('ats.org_id',%s,true), set_config('ats.user_id',%s,true)",
            (str(org_id), str(user_id)),
        )
        yield conn


def member(conn, org_id, role, job_id=None, team_role=None):
    """A member of the org, optionally assigned to a job's team.

    can_manage_job/can_view_job give a plain recruiter nothing on a job they
    did not create, so anything testing access to an application's records has
    to put the member on the team the way the product does.
    """
    user = one(
        conn,
        "insert into app_user (email, full_name) values (%s, %s) returning id",
        (f"{uuid.uuid4().hex}@acme.test", role.title()),
    )
    conn.execute(
        "insert into membership (org_id, user_id, role) values (%s,%s,%s)",
        (org_id, user["id"], role),
    )
    if job_id is not None:
        conn.execute(
            "insert into job_team_member (org_id, job_id, user_id, role) values (%s,%s,%s,%s)",
            (org_id, job_id, user["id"], team_role or role),
        )
    return user["id"]


def ask(conn, org_id, prompt="Describe a system you designed.", **fields):
    return one(
        conn,
        "insert into interview_question (org_id, prompt, guidance, tags, attribute_id)"
        " values (%s,%s,%s,%s,%s) returning id, prompt, retired_at",
        (
            org_id,
            prompt,
            fields.get("guidance"),
            fields.get("tags", []),
            fields.get("attribute_id"),
        ),
    )


def kit(conn, org_id, name="Backend phone screen"):
    return one(
        conn,
        "insert into interview_question_set (org_id, name) values (%s,%s) returning id",
        (org_id, name),
    )


def put_in_kit(conn, org_id, set_id, question_id, position=0):
    return one(
        conn,
        "insert into interview_question_set_item (org_id, set_id, question_id, position)"
        " values (%s,%s,%s,%s) returning id",
        (org_id, set_id, question_id, position),
    )


def interview_for(conn, org):
    return one(
        conn,
        "insert into interview (org_id, application_id, job_stage_id, kind, title)"
        " values (%s,%s,%s,'technical','System design') returning id",
        (org["org"], org["application"], org["stages"][0]["id"]),
    )


def scorecard_for(conn, org, user_id):
    template = one(
        conn, "select id from scorecard_template where org_id = %s limit 1", (org["org"],)
    )
    return one(
        conn,
        "insert into scorecard (org_id, application_id, template_id, submitted_by)"
        " values (%s,%s,%s,%s) returning id",
        (org["org"], org["application"], template["id"], user_id),
    )


# ---------------------------------------------------------------------------
# Who may edit the bank
# ---------------------------------------------------------------------------


def test_an_administrator_may_write_the_bank(conn, org):
    admin = member(conn, org["org"], "admin")

    with acting_as(conn, org["org"], admin) as c:
        row = one(
            c,
            "insert into interview_question (org_id, prompt, guidance)"
            " values (%s,'Tell me about a production incident.',"
            "'Listen for what they changed afterwards.') returning id",
            (org["org"],),
        )
        assert row["id"]


def test_a_member_reads_the_bank_but_cannot_rewrite_it(conn, org):
    ask(conn, org["org"], guidance="Listen for what they changed afterwards.")
    recruiter = member(conn, org["org"], "recruiter")

    # A recruiter running an interview needs the question and its guidance.
    with acting_as(conn, org["org"], recruiter) as c:
        visible = one(c, "select prompt, guidance from interview_question")
        assert visible["guidance"] == "Listen for what they changed afterwards."

    # ...but may not rewrite the bank between loops.
    with acting_as(conn, org["org"], recruiter) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute(
                "insert into interview_question (org_id, prompt) values (%s,'Improvised')",
                (org["org"],),
            )

    with acting_as(conn, org["org"], recruiter) as c:
        changed = c.execute("update interview_question set prompt = 'Reworded'")
        assert changed.rowcount == 0


def test_another_organization_cannot_see_the_bank(conn, org):
    ask(conn, org["org"])

    other = one(
        conn, "insert into organization (name, slug) values ('Other','other') returning id"
    )
    outsider = member(conn, other["id"], "owner")

    with acting_as(conn, other["id"], outsider) as c:
        assert c.execute("select count(*) as n from interview_question").fetchone()["n"] == 0


# ---------------------------------------------------------------------------
# Retiring rather than deleting
# ---------------------------------------------------------------------------


def test_a_question_that_has_been_asked_cannot_be_deleted(conn, org):
    question = ask(conn, org["org"])
    card = scorecard_for(conn, org, org["user"])
    conn.execute(
        "insert into interview_question_note (org_id, scorecard_id, question_id, prompt, note)"
        " values (%s,%s,%s,%s,'Walked through a sharded queue.')",
        (org["org"], card["id"], question["id"], question["prompt"]),
    )

    with pytest.raises(psycopg.errors.RestrictViolation, match="retire it instead"):
        conn.execute("delete from interview_question where id = %s", (question["id"],))


def test_a_question_still_in_a_kit_cannot_be_deleted(conn, org):
    question = ask(conn, org["org"])
    put_in_kit(conn, org["org"], kit(conn, org["org"])["id"], question["id"])

    with pytest.raises(psycopg.errors.RestrictViolation, match="remove it from the kit"):
        conn.execute("delete from interview_question where id = %s", (question["id"],))


def test_an_unused_question_can_be_deleted_outright(conn, org):
    question = ask(conn, org["org"], prompt="A question nobody ever asked")
    conn.execute("delete from interview_question where id = %s", (question["id"],))
    assert conn.execute("select count(*) as n from interview_question").fetchone()["n"] == 0


def test_retiring_keeps_the_question_and_its_notes(conn, org):
    question = ask(conn, org["org"])
    card = scorecard_for(conn, org, org["user"])
    conn.execute(
        "insert into interview_question_note (org_id, scorecard_id, question_id, prompt)"
        " values (%s,%s,%s,%s)",
        (org["org"], card["id"], question["id"], question["prompt"]),
    )

    conn.execute(
        "update interview_question set retired_at = now() where id = %s", (question["id"],)
    )

    still_there = one(
        conn,
        "select q.retired_at, n.prompt from interview_question q"
        " join interview_question_note n on n.question_id = q.id where q.id = %s",
        (question["id"],),
    )
    assert still_there["retired_at"] is not None
    assert still_there["prompt"] == question["prompt"]


def test_a_note_keeps_the_question_as_it_was_asked(conn, org):
    question = ask(conn, org["org"], prompt="Describe a system you designed.")
    card = scorecard_for(conn, org, org["user"])
    conn.execute(
        "insert into interview_question_note (org_id, scorecard_id, question_id, prompt)"
        " values (%s,%s,%s,%s)",
        (org["org"], card["id"], question["id"], question["prompt"]),
    )

    conn.execute(
        "update interview_question set prompt = 'Describe a system you scaled.' where id = %s",
        (question["id"],),
    )

    note = one(
        conn, "select prompt from interview_question_note where question_id = %s", (question["id"],)
    )
    assert note["prompt"] == "Describe a system you designed."


# ---------------------------------------------------------------------------
# The link to a scorecard criterion is optional, and survives losing it
# ---------------------------------------------------------------------------


def test_a_question_outlives_the_criterion_it_scored(conn, org):
    attribute = one(
        conn,
        "select id from scorecard_attribute where org_id = %s order by position limit 1",
        (org["org"],),
    )
    question = ask(conn, org["org"], attribute_id=attribute["id"])

    conn.execute("delete from scorecard_attribute where id = %s", (attribute["id"],))

    kept = one(
        conn,
        "select prompt, attribute_id from interview_question where id = %s",
        (question["id"],),
    )
    assert kept["attribute_id"] is None
    assert kept["prompt"]


def test_a_question_needs_no_criterion(conn, org):
    assert ask(conn, org["org"], prompt="What are you hoping to learn here?")["id"]


# ---------------------------------------------------------------------------
# Kits
# ---------------------------------------------------------------------------


def test_a_kit_lists_each_question_once(conn, org):
    question = ask(conn, org["org"])
    set_id = kit(conn, org["org"])["id"]
    put_in_kit(conn, org["org"], set_id, question["id"], position=0)

    with pytest.raises(psycopg.errors.UniqueViolation):
        put_in_kit(conn, org["org"], set_id, question["id"], position=1)


def test_two_kits_may_share_a_question(conn, org):
    question = ask(conn, org["org"])
    put_in_kit(conn, org["org"], kit(conn, org["org"], "Phone screen")["id"], question["id"])
    put_in_kit(conn, org["org"], kit(conn, org["org"], "Onsite")["id"], question["id"])

    used = one(
        conn,
        "select count(*) as n from interview_question_set_item where question_id = %s",
        (question["id"],),
    )
    assert used["n"] == 2


def test_a_kit_in_use_by_a_stage_cannot_be_deleted(conn, org):
    set_id = kit(conn, org["org"])["id"]
    conn.execute(
        "insert into job_stage_question_set (org_id, job_stage_id, set_id) values (%s,%s,%s)",
        (org["org"], org["stages"][0]["id"], set_id),
    )

    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        conn.execute("delete from interview_question_set where id = %s", (set_id,))


# ---------------------------------------------------------------------------
# Dividing the questions across a panel
# ---------------------------------------------------------------------------


def test_one_question_belongs_to_one_interviewer_per_interview(conn, org):
    """The anti-duplication rule: a four-person loop should not ask the same
    opening question four times."""
    question = ask(conn, org["org"])
    session = interview_for(conn, org)
    first = member(conn, org["org"], "recruiter", org["job"])
    second = member(conn, org["org"], "hiring_manager", org["job"])

    conn.execute(
        "insert into interview_question_assignment (org_id, interview_id, question_id, assigned_to)"
        " values (%s,%s,%s,%s)",
        (org["org"], session["id"], question["id"], first),
    )

    with pytest.raises(psycopg.errors.UniqueViolation):
        conn.execute(
            "insert into interview_question_assignment"
            " (org_id, interview_id, question_id, assigned_to) values (%s,%s,%s,%s)",
            (org["org"], session["id"], question["id"], second),
        )


def test_the_same_question_may_be_assigned_on_a_later_interview(conn, org):
    question = ask(conn, org["org"])
    for _ in range(2):
        session = interview_for(conn, org)
        conn.execute(
            "insert into interview_question_assignment (org_id, interview_id, question_id)"
            " values (%s,%s,%s)",
            (org["org"], session["id"], question["id"]),
        )

    assigned = one(
        conn,
        "select count(*) as n from interview_question_assignment where question_id = %s",
        (question["id"],),
    )
    assert assigned["n"] == 2


def test_dividing_the_questions_takes_job_management_rights(conn, org):
    question = ask(conn, org["org"])
    session = interview_for(conn, org)
    interviewer = member(conn, org["org"], "interviewer", org["job"], team_role="coordinator")

    with acting_as(conn, org["org"], interviewer) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute(
                "insert into interview_question_assignment (org_id, interview_id, question_id)"
                " values (%s,%s,%s)",
                (org["org"], session["id"], question["id"]),
            )


# ---------------------------------------------------------------------------
# Notes belong to their author
# ---------------------------------------------------------------------------


def test_only_the_scorecard_author_records_notes_against_it(conn, org):
    question = ask(conn, org["org"])
    author = member(conn, org["org"], "recruiter", org["job"])
    colleague = member(conn, org["org"], "recruiter", org["job"])
    card = scorecard_for(conn, org, author)

    with acting_as(conn, org["org"], colleague) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute(
                "insert into interview_question_note"
                " (org_id, scorecard_id, question_id, prompt, note)"
                " values (%s,%s,%s,%s,'Sounded fine to me.')",
                (org["org"], card["id"], question["id"], question["prompt"]),
            )

    with acting_as(conn, org["org"], author) as c:
        written = one(
            c,
            "insert into interview_question_note"
            " (org_id, scorecard_id, question_id, prompt, note)"
            " values (%s,%s,%s,%s,'Walked through a sharded queue.') returning id",
            (org["org"], card["id"], question["id"], question["prompt"]),
        )
        assert written["id"]


def test_a_colleague_may_read_a_note_but_not_revise_it(conn, org):
    question = ask(conn, org["org"])
    author = member(conn, org["org"], "recruiter", org["job"])
    colleague = member(conn, org["org"], "recruiter", org["job"])
    card = scorecard_for(conn, org, author)
    conn.execute(
        "insert into interview_question_note (org_id, scorecard_id, question_id, prompt, note)"
        " values (%s,%s,%s,%s,'Walked through a sharded queue.')",
        (org["org"], card["id"], question["id"], question["prompt"]),
    )

    with acting_as(conn, org["org"], colleague) as c:
        assert c.execute("select count(*) as n from interview_question_note").fetchone()["n"] == 1
        changed = c.execute("update interview_question_note set note = 'Actually, no.'")
        assert changed.rowcount == 0


def test_one_note_per_question_per_scorecard(conn, org):
    question = ask(conn, org["org"])
    card = scorecard_for(conn, org, org["user"])
    for _ in range(1):
        conn.execute(
            "insert into interview_question_note (org_id, scorecard_id, question_id, prompt)"
            " values (%s,%s,%s,%s)",
            (org["org"], card["id"], question["id"], question["prompt"]),
        )

    with pytest.raises(psycopg.errors.UniqueViolation):
        conn.execute(
            "insert into interview_question_note (org_id, scorecard_id, question_id, prompt)"
            " values (%s,%s,%s,%s)",
            (org["org"], card["id"], question["id"], question["prompt"]),
        )


# ---------------------------------------------------------------------------
# Field rules
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("prompt", ["", "   ", "x" * 1001])
def test_a_question_needs_a_real_prompt(conn, org, prompt):
    with pytest.raises(psycopg.errors.CheckViolation):
        ask(conn, org["org"], prompt=prompt)


@pytest.mark.parametrize("tags", [[""], [None], ["t"] * 21])
def test_tags_are_kept_clean(conn, org, tags):
    with pytest.raises(psycopg.errors.CheckViolation):
        ask(conn, org["org"], tags=tags)


def test_a_kit_name_is_unique_per_organization(conn, org):
    kit(conn, org["org"], "Backend phone screen")
    with pytest.raises(psycopg.errors.UniqueViolation):
        kit(conn, org["org"], "Backend phone screen")


def test_changes_to_the_bank_are_audited(conn, org):
    admin = member(conn, org["org"], "admin")

    with acting_as(conn, org["org"], admin) as c:
        question = one(
            c,
            "insert into interview_question (org_id, prompt) values (%s,'Audited?') returning id",
            (org["org"],),
        )
        logged = one(
            c,
            "select action, entity_type from audit_log"
            " where entity_id = %s and entity_type = 'interview_question'",
            (question["id"],),
        )
        assert logged["action"] == "insert"
