"""Search ordering by stored activity (0154) and the capped blank-search count."""

from __future__ import annotations

import uuid

from test_search import find, names
from test_search import people as people

from ats.core import search


def activity(conn, candidate):
    row = conn.execute(
        "select last_activity_at from candidate_activity where candidate_id=%s", (candidate,)
    ).fetchone()
    return row and row["last_activity_at"]


def apply(conn, org, candidate, job, at):
    application = conn.execute(
        "insert into application (org_id, candidate_id, job_id) values (%s,%s,%s) returning id",
        (org["org"], candidate, job),
    ).fetchone()["id"]
    conn.execute(
        "update application set last_activity_at = %s::timestamptz where id = %s",
        (at, application),
    )
    return application


def other_job(conn, org, title="Hidden role"):
    return conn.execute(
        "insert into job (org_id, reference, title, status, created_by)"
        " values (%s,%s,%s,'open',%s) returning id",
        (org["org"], uuid.uuid4().hex[:8], title, org["user"]),
    ).fetchone()["id"]


def test_activity_follows_applications_and_merges(conn, org):
    conn.execute("select set_config('ats.org_id', %s, true)", (str(org["org"]),))
    fresh = conn.execute(
        "insert into candidate (org_id, first_name) values (%s,'Fresh') returning id",
        (org["org"],),
    ).fetchone()["id"]
    # A new profile is listed straight away, with nothing to order it by yet.
    assert conn.execute(
        "select count(*) as n from candidate_activity where candidate_id=%s", (fresh,)
    ).fetchone()["n"] == 1
    assert activity(conn, fresh) is None

    first = apply(conn, org, fresh, org["job"], "2026-01-01T00:00:00Z")
    assert activity(conn, fresh).isoformat().startswith("2026-01-01")
    second = apply(conn, org, fresh, other_job(conn, org), "2026-03-01T00:00:00Z")
    assert activity(conn, fresh).isoformat().startswith("2026-03-01")
    conn.execute("delete from application where id=%s", (second,))
    assert activity(conn, fresh).isoformat().startswith("2026-01-01")
    conn.execute("delete from application where id=%s", (first,))
    assert activity(conn, fresh) is None

    # A merge brings the merged-away profile's activity to the one kept.
    alias = conn.execute(
        "insert into candidate (org_id, first_name) values (%s,'Alias') returning id",
        (org["org"],),
    ).fetchone()["id"]
    apply(conn, org, alias, org["job"], "2026-05-01T00:00:00Z")
    conn.execute(
        "insert into candidate_merge (org_id, winner_id, loser_id, loser_snapshot)"
        " values (%s,%s,%s,'{}')",
        (org["org"], fresh, alias),
    )
    assert activity(conn, fresh).isoformat().startswith("2026-05-01")


def test_order_reflects_all_activity_but_only_visible_activity_is_shown(conn, org):
    """Decided 22 November 2026: ordering may reflect activity on jobs the
    reader cannot see; the date shown to them may not."""
    reader = conn.execute(
        "insert into app_user (email, full_name) values (%s,'Reader') returning id",
        (f"{uuid.uuid4()}@read.test",),
    ).fetchone()["id"]
    conn.execute(
        "insert into membership (org_id, user_id, role) values (%s,%s,'recruiter')",
        (org["org"], reader),
    )
    conn.execute(
        "insert into job_team_member (org_id, job_id, user_id, role) values (%s,%s,%s,'recruiter')",
        (org["org"], org["job"], reader),
    )
    hidden = other_job(conn, org)
    busy, steady = [
        conn.execute(
            "insert into candidate (org_id, first_name) values (%s,%s) returning id",
            (org["org"], name),
        ).fetchone()["id"]
        for name in ("Busy", "Steady")
    ]
    apply(conn, org, busy, org["job"], "2026-01-01T00:00:00Z")
    apply(conn, org, busy, hidden, "2026-06-01T00:00:00Z")
    apply(conn, org, steady, org["job"], "2026-03-01T00:00:00Z")

    conn.execute("select set_config('ats.org_id', %s, true)", (str(org["org"]),))
    conn.execute("select set_config('ats.user_id', %s, true)", (str(reader),))
    for filters in ({}, {"job_id": org["job"]}):
        result = find(conn, **filters)
        rows = {row["name"]: row for row in result.rows}
        order = names(result)
        assert order.index("Busy") < order.index("Steady")
        assert rows["Busy"]["last_activity_at"].isoformat().startswith("2026-01-01")


def test_a_blank_search_counts_a_little_ahead_and_says_so(conn, people, monkeypatch):
    monkeypatch.setattr(search, "COUNT_AHEAD", 2)
    blank = find(conn, limit=1)
    assert blank.capped and blank.total == 2
    later = find(conn, limit=1, offset=1)
    assert later.capped and later.total == 3
    near_end = find(conn, limit=1, offset=3)
    assert not near_end.capped and near_end.total == 4
    # Every other search still counts exactly.
    typed = find(conn, query="example.test", limit=1)
    assert not typed.capped
    assert typed.total == len(find(conn, query="example.test", limit=100).rows) >= 3


def test_blank_and_typed_searches_agree_on_who_is_visible(conn, people):
    everyone = {row["candidate_id"] for row in find(conn, limit=100).rows}
    typed = {row["candidate_id"] for row in find(conn, query="example.test", limit=100).rows}
    assert typed <= everyone
    assert len(everyone) == find(conn).total
