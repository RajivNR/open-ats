"""A role is only on the careers site while it is open (0142).

The rule used to live in the requisition PATCH route, so every other way of
closing a job left its postings published. These tests put the rule where no
route can miss it, and pin the one thing that is easy to break: the order the
job's triggers run in.
"""

from __future__ import annotations

import psycopg
import pytest
from test_http import http as http


def posting_status(db, job):
    return db.execute(
        "select status::text as s from job_posting where job_id=%s", (job,)
    ).fetchone()["s"]


def published(db, data, job=None):
    """Put a role on the careers site, by hand, as the fixture's job already is."""
    job = job or data["job"]
    db.execute("update job set status='open', opened_at=now() where id=%s", (job,))
    db.execute(
        "insert into job_posting (org_id, job_id, channel_id, title, body_md, status, published_at)"
        " select %s,%s,id,'Engineer','Build things','published',now() from posting_channel"
        "  where org_id=%s and kind='careers_site'"
        " on conflict (job_id, channel_id, locale) do update"
        "   set status='published', published_at=now(), unpublished_at=null",
        (data["org"], job, data["org"]),
    )
    return job


@pytest.mark.parametrize("ending", ["closed", "filled", "cancelled"])
def test_a_role_that_ends_comes_off_the_careers_site_however_it_ended(http, ending):
    client, db, data = http
    job = published(db, data)
    assert posting_status(db, job) == "published"
    # Not through the route that used to carry this rule: straight at the table.
    db.execute("update job set status=%s, closed_at=now() where id=%s", (ending, job))
    assert posting_status(db, job) == "unpublished"


def test_a_role_on_hold_keeps_its_posting(http):
    client, db, data = http
    job = published(db, data)
    db.execute("update job set status='on_hold' where id=%s", (job,))
    assert posting_status(db, job) == "published", "pausing a role is not ending it"


def test_nothing_can_be_published_for_a_role_that_has_ended(http):
    client, db, data = http
    job = published(db, data)
    db.execute("update job set status='closed', closed_at=now() where id=%s", (job,))
    with pytest.raises(psycopg.errors.RestrictViolation, match="cannot be published"):
        db.execute(
            "update job_posting set status='published', published_at=now() where job_id=%s", (job,)
        )
    assert posting_status(db, job) == "unpublished"


def test_closing_a_role_still_tells_google_the_page_has_gone(http):
    """Pins the trigger order: unpublishing before 0045 looks loses the notice."""
    client, db, data = http
    job = published(db, data)
    db.execute("delete from search_notification where job_id=%s", (job,))
    db.execute("update job set status='closed', closed_at=now() where id=%s", (job,))
    kinds = [
        row["kind"]
        for row in db.execute(
            "select kind from search_notification where job_id=%s order by created_at", (job,)
        ).fetchall()
    ]
    assert kinds == ["URL_DELETED"]
