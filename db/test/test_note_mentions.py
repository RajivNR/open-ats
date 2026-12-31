"""Mentioning colleagues in notes (migration 0076)."""

from __future__ import annotations

import uuid

import psycopg
import pytest
from test_http import add_member, apply, login
from test_http import http as http
from test_requisition_approvals import sign_in_as


def run(client):
    from ats.core.team_notices import send_team_notices

    return client.portal.call(send_team_notices)


def candidate_of(db, application):
    return str(
        db.execute("select candidate_id from application where id = %s", (application,))
        .fetchone()["candidate_id"]
    )


def setting(db, data):
    """A recruiter and hiring manager on the job, and a recruiter who is not."""
    people = {}
    for key, role, name, on_team in (
        ("riley", "recruiter", "Riley Recruiter", True),
        ("hana", "hiring_manager", "Hana Manager", True),
        ("otto", "recruiter", "Otto Outside", False),
    ):
        email = f"{key}-{data['slug']}@example.test"
        people[key] = str(add_member(db, data["org"], role, email, name))
        people[f"{key}_email"] = email
        if on_team:
            db.execute(
                "insert into job_team_member (org_id, job_id, user_id, role)"
                " values (%s, %s, %s, %s)",
                (data["org"], data["job"], people[key],
                 "hiring_manager" if role == "hiring_manager" else "recruiter"),
            )
    return people


def note(client, candidate, body, mentions=(), visibility="team"):
    return client.post(
        f"/api/candidates/{candidate}/notes",
        json={"body_md": body, "mentions": list(mentions), "visibility": visibility},
    )


def test_a_mention_names_people_who_can_see_the_candidate_and_emails_them(http):
    client, db, data = http
    people = setting(db, data)
    ada = candidate_of(db, apply(client, data))
    login(client, data)

    offered = client.get(f"/api/candidates/{ada}/mentionable").json()
    assert [p["full_name"] for p in offered] == ["Hana Manager", "Riley Recruiter"]

    refused = note(client, ada, "@Otto Outside have a look", [people["otto"]])
    assert refused.status_code == 422
    assert refused.json()["detail"] == (
        "Otto Outside cannot see this candidate, so the note cannot mention them."
    )
    assert client.get(f"/api/candidates/{ada}/notes").json() == []

    written = note(client, ada, "@Riley Recruiter can you call her?", [people["riley"]])
    assert written.status_code == 201, written.text
    assert written.json()["mentions"] == [
        {"user_id": people["riley"], "full_name": "Riley Recruiter"}
    ]
    [listed] = client.get(f"/api/candidates/{ada}/notes").json()
    assert listed["mentions"] == written.json()["mentions"]

    run(client)
    mails = db.execute(
        "select to_address::text as to_address, subject, body_text from system_email"
        " where org_id = %s and purpose = 'team_notice'",
        (data["org"],),
    ).fetchall()
    assert [(m["to_address"], m["subject"]) for m in mails] == [
        (people["riley_email"], "Owner mentioned you: Ada Lovelace")
    ]
    assert f"/candidates/{ada}?tab=notes" in mails[0]["body_text"]
    # The note stays in the workspace; the email only points at it.
    assert "call her" not in mails[0]["body_text"]
    run(client)
    assert db.execute(
        "select count(*) as n from system_email where org_id=%s and purpose='team_notice'",
        (data["org"],),
    ).fetchone()["n"] == 1

    # The person mentioned finds it on their Overview too.
    sign_in_as(client, people["riley_email"])
    overview = client.get("/api/overview").json()
    assert overview["mentions_total"] == 1
    [mention] = overview["mentions"]
    assert (mention["candidate_name"], mention["author_name"]) == ("Ada Lovelace", "Owner")
    assert mention["excerpt"] == "@Riley Recruiter can you call her?"


def test_a_restricted_note_reaches_only_its_author_and_the_people_it_mentions(http):
    client, db, data = http
    people = setting(db, data)
    ada = candidate_of(db, apply(client, data))
    sign_in_as(client, people["riley_email"])

    assert note(client, ada, "Just us", [], "restricted").status_code == 422
    assert note(client, ada, "Mine", [people["hana"]], "private").status_code == 422
    written = note(client, ada, "@Hana Manager salary is above band", [people["hana"]],
                   "restricted")
    assert written.status_code == 201, written.text
    note(client, ada, "Everyone may read this")

    def bodies():
        return [n["body_md"] for n in client.get(f"/api/candidates/{ada}/notes").json()]

    assert bodies() == ["Everyone may read this", "@Hana Manager salary is above band"]
    sign_in_as(client, people["hana_email"])
    assert bodies() == ["Everyone may read this", "@Hana Manager salary is above band"]
    # The organization's administrator sees the candidate, not this note.
    sign_in_as(client, data["email"])
    assert bodies() == ["Everyone may read this"]
    assert client.get("/api/overview").json()["mentions"] == []


def test_mentions_are_written_only_by_the_author_and_read_only_with_the_note(http):
    client, db, data = http
    people = setting(db, data)
    ada = candidate_of(db, apply(client, data))
    sign_in_as(client, people["riley_email"])
    written = note(client, ada, "@Hana Manager thoughts?", [people["hana"]]).json()

    def as_member(user, sql, params=()):
        with db.transaction():
            db.execute("set local role ats_app")
            db.execute(
                "select set_config('ats.org_id', %s, true), set_config('ats.user_id', %s, true)",
                (str(data["org"]), str(user)),
            )
            return db.execute(sql, params).fetchall()

    seen = "select user_id from note_mention where note_id = %s"
    assert [r["user_id"] for r in as_member(people["hana"], seen, (written["id"],))] == [
        uuid.UUID(people["hana"])
    ]
    # Someone who cannot see the note cannot see who it mentions.
    assert as_member(people["otto"], seen, (written["id"],)) == []
    # Nobody adds a mention to someone else's note, or edits one.
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        as_member(
            people["hana"],
            "insert into note_mention (org_id, note_id, user_id) values (%s, %s, %s)",
            (data["org"], written["id"], people["otto"]),
        )
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        as_member(people["riley"], "delete from note_mention where note_id = %s",
                  (written["id"],))
    # Nor does its author mention someone who cannot see the candidate.
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        as_member(
            people["riley"],
            "insert into note_mention (org_id, note_id, user_id) values (%s, %s, %s)",
            (data["org"], written["id"], people["otto"]),
        )
