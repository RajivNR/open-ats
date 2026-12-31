"""An interview's own status: which moves are allowed, and when it is held (0140).

Before 0140 nothing ever wrote 'completed' or 'no_show'. Every reader that
needed to know whether an interview had happened inferred it from the clock,
separately. These tests hold the single answer in place.
"""

from __future__ import annotations

import psycopg
import pytest
from test_http import add_member
from test_http import http as http
from test_overview import apply_as, book


def status_of(db, interview):
    row = db.execute("select status::text as s from interview where id=%s", (interview,))
    return row.fetchone()["s"]


def sweep(db):
    return db.execute("select complete_due_interviews(500) as n").fetchone()["n"]


def set_status(db, interview, status):
    db.execute("update interview set status=%s where id=%s", (status, interview))


def test_an_interview_whose_window_has_passed_is_marked_held(http):
    client, db, data = http
    owen = apply_as(client, data, "Owen", "owen.lifecycle@example.test")
    held = book(db, data, owen, data["user"], when="-2 days")
    # Ends in an hour's time, so it is still running: not held yet.
    running = book(db, data, owen, data["user"], when="-10 minutes")
    ahead = book(db, data, owen, data["user"], when="2 days")
    cancelled = book(db, data, owen, data["user"], when="-3 days", status="cancelled")
    missed = book(db, data, owen, data["user"], when="-3 days")
    set_status(db, missed, "no_show")
    unscheduled = db.execute(
        "insert into interview (org_id, application_id, kind, title, status)"
        " values (%s,%s,'onsite','Onsite','unscheduled') returning id",
        (data["org"], owen),
    ).fetchone()["id"]

    sweep(db)
    assert status_of(db, held) == "completed"
    assert status_of(db, running) == "scheduled"
    assert status_of(db, ahead) == "scheduled"
    # Nothing the sweep touches was decided by a person.
    assert status_of(db, cancelled) == "cancelled"
    assert status_of(db, missed) == "no_show"
    assert status_of(db, unscheduled) == "unscheduled"
    # Running it again has nothing left to do.
    assert sweep(db) == 0


def test_an_interview_with_no_end_time_is_assumed_to_last_an_hour(http):
    client, db, data = http
    owen = apply_as(client, data, "Owen", "owen.hour@example.test")
    interview = db.execute(
        "insert into interview (org_id, application_id, kind, title, status, scheduled_start)"
        " values (%s,%s,'technical','Technical','scheduled', now() - interval '30 minutes')"
        " returning id",
        (data["org"], owen),
    ).fetchone()["id"]
    sweep(db)
    assert status_of(db, interview) == "scheduled", "half an hour in, it is still running"

    db.execute(
        "update interview set scheduled_start = now() - interval '90 minutes' where id=%s",
        (interview,),
    )
    sweep(db)
    assert status_of(db, interview) == "completed"


@pytest.mark.parametrize(
    ("start", "wanted"),
    [
        ("cancelled", "scheduled"),
        ("cancelled", "completed"),
        ("completed", "scheduled"),
        ("completed", "cancelled"),
        ("no_show", "cancelled"),
        ("unscheduled", "completed"),
    ],
)
def test_an_impossible_move_between_states_is_refused(http, start, wanted):
    client, db, data = http
    owen = apply_as(client, data, "Owen", f"owen.{start}.{wanted}@example.test")
    # Created in the state under test: an insert is not a move, so the rule
    # being tested is only the one the update asks for.
    interview = db.execute(
        "insert into interview (org_id, application_id, kind, title, status, scheduled_start)"
        " values (%s,%s,'technical','Technical',%s,"
        "         case when %s = 'unscheduled' then null else now() - interval '2 days' end)"
        " returning id",
        (data["org"], owen, start, start),
    ).fetchone()["id"]
    with pytest.raises(psycopg.errors.RestrictViolation, match="cannot go from"):
        set_status(db, interview, wanted)
    assert status_of(db, interview) == start


def test_what_was_recorded_can_be_corrected_and_an_edit_is_never_a_move(http):
    client, db, data = http
    owen = apply_as(client, data, "Owen", "owen.correct@example.test")
    interview = book(db, data, owen, data["user"], when="-2 days")
    sweep(db)
    assert status_of(db, interview) == "completed"
    # Nobody turned up after all, and back again.
    set_status(db, interview, "no_show")
    set_status(db, interview, "completed")
    assert status_of(db, interview) == "completed"
    # An ordinary edit leaves the status alone, so it never meets the rule.
    db.execute(
        "update interview set location_text='Room 2', status=status where id=%s", (interview,)
    )
    assert status_of(db, interview) == "completed"


def test_feedback_does_not_wait_for_the_sweep_and_stops_for_a_no_show(http):
    client, db, data = http
    owen = apply_as(client, data, "Owen", "owen.feedback@example.test")
    ivy = add_member(db, data["org"], "interviewer", f"ivy-{data['slug']}@example.test", "Ivy")
    held = book(db, data, owen, ivy, when="-2 days")
    ahead = book(db, data, owen, ivy, when="2 days")

    def may(interview):
        db.execute("select set_config('ats.org_id', %s, false)", (str(data["org"]),))
        db.execute("select set_config('ats.user_id', %s, false)", (str(ivy),))
        return db.execute(
            "select can_submit_interview_feedback(%s) as ok", (interview,)
        ).fetchone()["ok"]

    # Still 'scheduled' because the worker has not run: feedback is owed anyway.
    assert status_of(db, held) == "scheduled"
    assert may(held) is True
    assert may(ahead) is False

    sweep(db)
    assert status_of(db, held) == "completed"
    assert may(held) is True

    set_status(db, held, "no_show")
    assert may(held) is False
