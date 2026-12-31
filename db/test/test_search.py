"""Tests for candidate search.

Two halves. The query builder is pure and tested directly, because it is the
part that turns untrusted text into a tsquery and must not be able to produce
anything but a tsquery. The search itself is tested against real rows, because
the ranking only means something in the presence of competing matches.

    DATABASE_URL=postgres://postgres:...@localhost:5432/postgres pytest db/test
"""

from __future__ import annotations

import asyncio

import pytest

from ats.core import search
from ats.core.search import Filters, looks_like_phone, to_tsquery


def run(coro):
    return asyncio.run(coro)


class _SyncConn:
    def __init__(self, conn):
        self._conn = conn

    async def execute(self, sql, params=None):
        cur = self._conn.execute(sql, params)

        class _Result:
            async def fetchone(inner):
                return cur.fetchone()

            async def fetchall(inner):
                return cur.fetchall()

        return _Result()


# ---------------------------------------------------------------------------
# Building the query
# ---------------------------------------------------------------------------


def test_the_last_term_is_a_prefix():
    """So results move while someone is still typing."""
    assert to_tsquery("engin") == "engin:*"


def test_every_term_must_match():
    assert to_tsquery("senior engineer") == "senior:* & engineer:*"


@pytest.mark.parametrize("text", ["", "   ", None, "!!!", "&|()"])
def test_nothing_searchable_produces_no_query(text):
    assert to_tsquery(text) is None


@pytest.mark.parametrize(
    "hostile",
    [
        "'); drop table candidate;--",
        "foo & bar | baz",
        "a:*:*:*",
        "(((",
        "x' or '1'='1",
    ],
)
def test_hostile_input_cannot_escape_the_tsquery(hostile):
    """The operators that give a tsquery meaning are stripped, not escaped.

    Nothing here can become a boolean operator, a parenthesis, or a statement
    terminator, so the worst an attacker achieves is a search that finds nothing.
    """
    result = to_tsquery(hostile)
    if result is None:
        return
    for forbidden in ["'", ";", "(", ")", "|", "&&", "--"]:
        assert forbidden not in result.replace(" & ", " "), f"{forbidden!r} survived"


def test_terms_are_capped():
    """A thousand-term query is not a search, it is a way to spend our CPU."""
    result = to_tsquery(" ".join(f"term{i}" for i in range(200)))
    assert result is not None
    assert result.count("&") == search.MAX_TERMS - 1


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2025550147", "2025550147"),
        ("+1 (202) 555-0147", "12025550147"),
        ("12345", None),  # Too short to be a phone search.
        ("engineer", None),
    ],
)
def test_phone_digits_are_extracted_only_when_plausible(text, expected):
    assert looks_like_phone(text) == expected


# ---------------------------------------------------------------------------
# Searching
# ---------------------------------------------------------------------------


@pytest.fixture
def people(conn, org):
    """Three candidates whose only overlap is what we are about to search for."""
    # Search matching now explicitly uses the signed-in caller's visibility.
    # These ranking tests need an administrator who can see all fixture people.
    conn.execute("update membership set role='admin' where user_id=%s", (org["user"],))
    conn.execute("select set_config('ats.org_id', %s, true)", (str(org["org"]),))
    conn.execute("select set_config('ats.user_id', %s, true)", (str(org["user"]),))
    rows = {}
    for first, last, email, phone in [
        ("Edith", "Clarke", "edith@example.test", "+44 20 7946 0958"),
        ("Grace", "Hopper", "grace@example.test", "+1 202 555 0147"),
        ("Alan", "Turing", "alan@example.test", None),
    ]:
        cand = conn.execute(
            "insert into candidate (org_id, first_name, last_name, current_title,"
            " current_company) values (%s,%s,%s,%s,%s) returning id",
            (org["org"], first, last, "Engineer", "Analytical Engines"),
        ).fetchone()
        conn.execute(
            "insert into candidate_email (org_id, candidate_id, email, is_primary)"
            " values (%s,%s,%s,true)",
            (org["org"], cand["id"], email),
        )
        if phone:
            conn.execute(
                "insert into candidate_phone (org_id, candidate_id, phone) values (%s,%s,%s)",
                (org["org"], cand["id"], phone),
            )
        rows[first] = cand["id"]

    # Only Ada has this skill, and only Grace worked here.
    skill = conn.execute(
        "insert into skill (org_id, name) values (%s,'Kubernetes') returning id",
        (org["org"],),
    ).fetchone()
    conn.execute(
        "insert into candidate_skill (org_id, candidate_id, skill_id, source)"
        " values (%s,%s,%s,'parsed')",
        (org["org"], rows["Edith"], skill["id"]),
    )
    conn.execute(
        "insert into candidate_work_experience (org_id, candidate_id, company, title, source)"
        " values (%s,%s,'Stripe','Staff Engineer','parsed')",
        (org["org"], rows["Grace"]),
    )
    return rows


def find(conn, **kwargs):
    conn.execute("set local role ats_app")
    try:
        return run(search.search(_SyncConn(conn), Filters(**kwargs)))
    finally:
        conn.execute("reset role")


def names(result):
    return [row["name"] for row in result.rows]


def test_an_empty_query_returns_everyone(conn, people):
    result = find(conn)
    # The org fixture creates one candidate too.
    assert result.total == 4


def test_search_by_name(conn, people):
    assert names(find(conn, query="clarke")) == ["Edith Clarke"]


def test_search_by_partial_name(conn, people):
    assert names(find(conn, query="hopp")) == ["Grace Hopper"]


def test_search_by_skill_finds_only_who_has_it(conn, people):
    """The whole reason this migration existed: skills are not on the candidate row."""
    assert names(find(conn, query="kubernetes")) == ["Edith Clarke"]


def test_search_by_former_employer(conn, people):
    assert names(find(conn, query="stripe")) == ["Grace Hopper"]


def test_search_by_email(conn, people):
    assert names(find(conn, query="grace@example.test")) == ["Grace Hopper"]


def test_search_by_phone_ignoring_punctuation_and_country_code(conn, people):
    """People type the fragment they have, not the format we stored."""
    assert names(find(conn, query="2025550147")) == ["Grace Hopper"]


def test_an_email_match_outranks_a_skill_match(conn, people):
    """Someone searching an address has already found their person."""
    by_email = find(conn, query="edith@example.test").rows[0]
    by_skill = find(conn, query="kubernetes").rows[0]
    assert by_email["rank"] > by_skill["rank"]


def test_all_terms_must_match(conn, people):
    assert find(conn, query="grace kubernetes").total == 0


def test_a_redacted_candidate_never_appears(conn, people):
    """Erasure has to mean erasure, including from the search everyone uses."""
    conn.execute(
        "update candidate set redacted_at = now(), first_name = null, last_name = null"
        " where id = %s",
        (people["Edith"],),
    )
    assert names(find(conn, query="clarke")) == []
    assert find(conn).total == 3


def test_the_unreviewed_filter_finds_unchecked_extractions(conn, people):
    result = find(conn, unreviewed_only=True)
    # Only Grace has an unconfirmed parsed work-experience row.
    assert names(result) == ["Grace Hopper"]


def test_results_carry_the_unreviewed_count(conn, people):
    row = next(r for r in find(conn, query="hopper").rows)
    assert row["unreviewed"] == 1


def test_paging_does_not_lose_or_repeat_anyone(conn, people):
    first = find(conn, limit=2, offset=0)
    second = find(conn, limit=2, offset=2)
    assert first.total == second.total == 4
    assert len(first.rows) == 2
    assert not set(names(first)) & set(names(second))


def test_empty_page_keeps_the_matching_total(conn, people):
    result = find(conn, limit=2, offset=100)
    assert result.total == 4
    assert result.rows == []


def test_identical_names_have_stable_page_boundaries(conn, people, org):
    conn.execute(
        "insert into candidate (org_id, first_name, last_name) values (%s, 'Alan', 'Turing')",
        (org["org"],),
    )
    whole = find(conn).rows
    paged = [find(conn, limit=1, offset=i).rows[0] for i in range(5)]
    assert [r["candidate_id"] for r in paged] == [r["candidate_id"] for r in whole]


def test_hostile_input_returns_nothing_rather_than_failing(conn, people):
    """The end-to-end version of the sanitisation tests above."""
    result = find(conn, query="'); drop table candidate;--")
    assert result.total == 0
    # And the table is still there.
    assert find(conn).total == 4


def test_a_merged_profile_is_searched_with_everything_merged_into_it(conn, org, people):
    duplicate = conn.execute(
        "insert into candidate (org_id, first_name, last_name) values (%s,'Edie','Clark')"
        " returning id",
        (org["org"],),
    ).fetchone()["id"]
    application = conn.execute(
        "insert into application (org_id, candidate_id, job_id) values (%s,%s,%s) returning id",
        (org["org"], duplicate, org["job"]),
    ).fetchone()["id"]
    conn.execute(
        "update application set last_activity_at = now() + interval '1 day' where id = %s",
        (application,),
    )
    conn.execute(
        "insert into candidate_merge (org_id, winner_id, loser_id, loser_snapshot)"
        " values (%s,%s,%s,'{}')",
        (org["org"], people["Edith"], duplicate),
    )
    conn.execute("select set_config('ats.org_id', %s, true)", (str(org["org"]),))
    # The duplicate's application is Edith's now: the job filter finds her,
    # not the merged-away profile, and its activity puts her first.
    assert names(find(conn, job_id=org["job"])) == ["Edith Clarke", "Ada Lovelace"]
