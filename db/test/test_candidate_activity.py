"""One person's activity, newest first, under the caller's own access (0093 round)."""

from __future__ import annotations

import uuid

from test_http import add_member, apply, login
from test_http import http as http
from test_requisition_approvals import sign_in_as


def candidate_of(db, application):
    return str(
        db.execute("select candidate_id from application where id=%s", (application,)).fetchone()[
            "candidate_id"
        ]
    )


def activity(client, candidate, **params):
    response = client.get(f"/api/candidates/{candidate}/activity", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_everything_that_happened_reads_newest_first(http):
    client, db, data = http
    application = apply(client, data)
    candidate = candidate_of(db, application)
    login(client, data)
    assert client.post(f"/api/candidates/{candidate}/notes",
                       json={"body_md": "Strong systems answers."}).status_code == 201
    sent = client.post(
        f"/api/candidates/{candidate}/messages",
        json={"to": ["ada@example.test"], "subject": "Next steps", "body_text": "Hello Ada"},
    )
    assert sent.status_code == 201, sent.text
    reason = db.execute(
        "select id from reason_code where org_id=%s and code='skills_gap'", (data["org"],)
    ).fetchone()["id"]
    assert client.post(f"/api/applications/{application}/reject",
                       json={"reason_code_id": str(reason)}).status_code == 200
    tag = client.post("/api/tags", json={"name": "Strong", "colour": "green"}).json()
    client.post(f"/api/tags/{tag['id']}/candidates", json={"candidate_ids": [candidate]})

    found = activity(client, candidate)
    kinds = [e["kind"] for e in found["events"]]
    titles = [e["title"] for e in found["events"]]
    # Everything in one list; what happened last comes first.
    assert set(kinds) >= {"application", "note", "email", "tag", "consent"}
    assert titles.index("Tagged Strong") < titles.index("Rejected") < titles.index("Applied")
    rejected = next(e for e in found["events"] if e["title"] == "Rejected")
    assert rejected["detail"].startswith("Skills") and rejected["job_title"] == "Engineer"
    assert rejected["actor"] == "Owner" and rejected["tab"] == "applications"
    assert rejected["application_id"] == application
    email = next(e for e in found["events"] if e["kind"] == "email")
    assert email["title"] == "Email waiting to send" and email["detail"] == "Next steps"
    assert email["tab"] == "messages"
    consent = next(e for e in found["events"] if e["kind"] == "consent")
    assert consent["title"] == "Agreed to their application being processed"
    assert found["counts"]["application"] == 2 and found["counts"]["note"] == 1
    assert found["next_before"] is None

    # One kind, and a page at a time.
    notes = activity(client, candidate, kind="note")
    assert [e["detail"] for e in notes["events"]] == ["Strong systems answers."]
    first = activity(client, candidate, limit=2)
    assert len(first["events"]) == 2 and first["next_before"]
    rest = activity(client, candidate, before=first["next_before"], limit=50)
    assert [e["title"] for e in first["events"] + rest["events"]] == titles


def test_it_shows_only_what_the_caller_may_see(http):
    client, db, data = http
    application = apply(client, data)
    candidate = candidate_of(db, application)
    login(client, data)
    assert client.post(f"/api/candidates/{candidate}/notes",
                       json={"body_md": "Mine alone", "visibility": "private"}).status_code == 201
    interview = db.execute(
        "insert into interview (org_id, application_id, kind, title, status, scheduled_start,"
        " scheduled_end, timezone) values (%s, %s, 'technical', 'Systems', 'completed',"
        " now() - interval '2 hours', now() - interval '1 hour', 'Europe/London') returning id",
        (data["org"], application),
    ).fetchone()["id"]
    db.execute(
        "insert into scorecard (org_id, application_id, interview_id, template_id, submitted_by,"
        " overall, submitted_at) select %s, %s, %s, t.id, %s, 'strong_yes', now()"
        " from scorecard_template t where t.org_id = %s limit 1",
        (data["org"], application, interview, data["user"], data["org"]),
    )
    db.execute(
        "insert into offer (org_id, application_id, status, base_salary, currency, pay_interval,"
        " created_by) values (%s, %s, 'draft', 90000, 'GBP', 'year', %s)",
        (data["org"], application, data["user"]),
    )
    mine = activity(client, candidate)
    feedback = next(e for e in mine["events"] if e["kind"] == "feedback")
    # Who sent feedback and when, never what they recommended.
    assert feedback["title"] == "Feedback sent" and feedback["detail"] == "Systems"
    assert "strong" not in str(feedback).lower()
    offers = [e["detail"] for e in mine["events"] if e["kind"] == "offer"]
    assert offers == ["GBP 90,000 per year"]
    assert any(e["title"] == "Private note" for e in mine["events"])

    # An assigned interviewer sees the interview, not the offer or someone's private note.
    email = f"interviewer-{data['slug']}@example.test"
    member = add_member(db, data["org"], "interviewer", email)
    db.execute(
        "insert into interview_participant (org_id, interview_id, user_id, role)"
        " values (%s, %s, %s, 'interviewer')",
        (data["org"], interview, member),
    )
    sign_in_as(client, email)
    theirs = activity(client, candidate)
    kinds = {e["kind"] for e in theirs["events"]}
    assert "interview" in kinds and "offer" not in kinds and "note" not in kinds

    # Someone who cannot see the person learns nothing about them.
    outsider = f"outsider-{data['slug']}@example.test"
    add_member(db, data["org"], "recruiter", outsider)
    sign_in_as(client, outsider)
    assert client.get(f"/api/candidates/{candidate}/activity").status_code == 403
    assert client.get(f"/api/candidates/{uuid.uuid4()}/activity").status_code == 403
