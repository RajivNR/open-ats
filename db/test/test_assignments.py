"""Assignments: take-home tasks and timed tests (migration 0120)."""

from __future__ import annotations

import datetime as dt
import re

from test_http import PASSWORD, add_member, apply, login
from test_http import http as http

TASK = {
    "title": "Design a rate limiter",
    "instructions": "Sketch a rate limiter for our public API. A page is plenty.",
}
TEST = {
    "title": "SQL test",
    "brief": "Five questions on SQL. Have 30 minutes free.",
    "instructions": "1. Write a query that finds duplicate emails.",
    "time_limit_minutes": 30,
}


def due(days=5):
    return (dt.datetime.now(dt.UTC) + dt.timedelta(days=days)).isoformat()


def link_for(db, org, address="ada@example.test"):
    row = db.execute(
        "select body_text from system_email where to_address = %s and purpose = 'assignment'"
        " and org_id = %s"
        " order by created_at desc limit 1",
        (address, org),
    ).fetchone()
    return re.search(r"/assignment/(\S+)", row["body_text"]).group(1)


def send(client, application, **body):
    response = client.post(f"/api/applications/{application}/assignments",
                           json={"due_at": due(), **body})
    assert response.status_code == 201, response.text
    return response.json()


def anonymous(client):
    client.post("/api/auth/logout")
    client.cookies.clear()


def test_a_take_home_task_is_sent_answered_once_and_read_by_the_team(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    [sent] = send(client, application, **TASK)
    assert sent["status"] == "sent" and sent["notice"] is None and sent["can_manage"]
    email = db.execute(
        "select subject, body_text from system_email where purpose = 'assignment'"
        " and org_id = %s", (data["org"],)
    ).fetchone()
    assert email["subject"].endswith(": Design a rate limiter")
    assert "timed test" not in email["body_text"]
    token = link_for(db, data["org"])

    anonymous(client)
    page = client.get(f"/api/assignments/respond/{token}").json()
    assert page["state"] == "open" and page["first_name"] == "Ada"
    assert page["instructions"].startswith("Sketch a rate limiter")
    empty = client.post(f"/api/assignments/respond/{token}", data={"answer": " "})
    assert empty.status_code == 422
    handed = client.post(
        f"/api/assignments/respond/{token}",
        data={"answer": "Token bucket per key.", "url": "https://github.com/ada/limiter"},
        files={"file": ("design.md", b"# Token bucket\nRefill at 10/s.", "text/markdown")},
    )
    assert handed.status_code == 200, handed.text
    assert handed.json()["state"] == "submitted" and handed.json()["instructions"] is None
    again = client.post(f"/api/assignments/respond/{token}", data={"answer": "Second go"})
    assert again.status_code == 409

    login(client, data)
    [row] = client.get(f"/api/applications/{application}/assignments").json()
    assert row["status"] == "submitted" and row["minutes_late"] is None
    assert row["answer_text"] == "Token bucket per key."
    assert row["answer_url"] == "https://github.com/ada/limiter"
    assert row["document_name"] == "design.md"
    assert db.execute(
        "select count(*) as n from follow_up_task where title = 'Review the assignment: Design a"
        " rate limiter'"
    ).fetchone()["n"] == 1


def test_a_timed_test_hides_its_questions_until_the_clock_starts_and_marks_lateness(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    [sent] = send(client, application, **TEST)
    body = db.execute(
        "select body_text from system_email where purpose='assignment' and org_id=%s",
        (data["org"],),
    ).fetchone()
    assert "once you press Start you have 30 minutes" in body["body_text"]
    token = link_for(db, data["org"])

    anonymous(client)
    page = client.get(f"/api/assignments/respond/{token}").json()
    assert page["state"] == "open" and page["instructions"] is None
    assert page["brief"].startswith("Five questions")
    early = client.post(f"/api/assignments/respond/{token}", data={"answer": "guess"})
    assert early.status_code in (409, 422)

    started = client.post(f"/api/assignments/respond/{token}/start").json()
    assert started["state"] == "running" and started["instructions"].startswith("1. Write")
    assert started["ends_at"] is not None
    assert client.post(f"/api/assignments/respond/{token}/start").status_code in (409, 422)

    # The clock ran out ten minutes ago: still taken, marked late.
    db.execute(
        "update assignment set started_at = now() - interval '40 minutes' where id = %s",
        (sent["id"],),
    )
    late = client.post(f"/api/assignments/respond/{token}", data={"answer": "select ..."})
    assert late.status_code == 200 and late.json()["minutes_late"] in (10, 11)
    login(client, data)
    [row] = client.get(f"/api/applications/{application}/assignments").json()
    assert row["minutes_late"] in (10, 11) and row["status"] == "submitted"


def test_withdrawn_and_overdue_links_close_and_a_new_date_reopens_them(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    [first] = send(client, application, **TASK)
    old = link_for(db, data["org"])
    db.execute("update assignment set due_at = now() - interval '1 hour' where id = %s",
               (first["id"],))
    anonymous(client)
    assert client.get(f"/api/assignments/respond/{old}").json()["state"] == "expired"
    assert client.post(f"/api/assignments/respond/{old}", data={"answer": "x"}).status_code == 409

    login(client, data)
    [again] = client.post(
        f"/api/applications/{application}/assignments/{first['id']}/resend",
        json={"due_at": due(3)},
    ).json()
    assert again["status"] == "sent"
    new = link_for(db, data["org"])
    assert new != old
    anonymous(client)
    assert client.get(f"/api/assignments/respond/{old}").status_code == 404
    assert client.get(f"/api/assignments/respond/{new}").json()["state"] == "open"

    login(client, data)
    cancelled = client.post(f"/api/applications/{application}/assignments/{first['id']}/cancel")
    assert cancelled.json()[0]["status"] == "cancelled"
    anonymous(client)
    withdrawn = client.get(f"/api/assignments/respond/{new}").json()
    assert withdrawn["state"] == "withdrawn" and withdrawn["title"] is None


def test_reviews_stay_independent_until_your_own_is_in(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    [sent] = send(client, application, **TASK)
    anonymous(client)
    token = link_for(db, data["org"])
    client.post(f"/api/assignments/respond/{token}", data={"answer": "Token bucket."})

    # An interviewer on the panel can see the application, but does not manage the job.
    ivy = add_member(db, data["org"], "interviewer", "ivy@assignments.test", "Ivy Interviewer")
    login(client, data)
    start = dt.datetime.now(dt.UTC) + dt.timedelta(days=2)
    scheduled = client.post(f"/api/applications/{application}/interviews", json={
        "kind": "technical", "title": "Review call", "scheduled_start": start.isoformat(),
        "scheduled_end": (start + dt.timedelta(hours=1)).isoformat(), "timezone": "UTC",
        "participant_user_ids": [str(ivy)],
    })
    assert scheduled.status_code == 201, scheduled.text
    url = f"/api/applications/{application}/assignments/{sent['id']}/review"
    assert client.put(url, json={"recommendation": "yes", "notes": "Clear."}).status_code == 200

    anonymous(client)
    client.post("/api/auth/login", json={"email": "ivy@assignments.test", "password": PASSWORD})
    [seen] = client.get(f"/api/applications/{application}/assignments").json()
    assert not seen["can_manage"] and seen["reviews"] == [] and seen["reviews_hidden"] == 1
    assert client.post(f"/api/applications/{application}/assignments",
                       json={"due_at": due(), **TASK}).status_code == 403
    [after] = client.put(url, json={"recommendation": "mixed"}).json()
    assert after["my_review"]["recommendation"] == "mixed"
    assert [r["recommendation"] for r in after["reviews"]] == ["yes"]


def test_templates_are_kept_by_administrators(http):
    client, db, data = http
    login(client, data)
    made = client.post("/api/assignment-templates", json={**TEST, "due_days": 3})
    assert made.status_code == 201, made.text
    assert client.get("/api/assignment-templates").json()[0]["due_days"] == 3
    add_member(db, data["org"], "recruiter", "rex@assignments.test")
    anonymous(client)
    client.post("/api/auth/login", json={"email": "rex@assignments.test", "password": PASSWORD})
    assert len(client.get("/api/assignment-templates").json()) == 1
    assert client.post("/api/assignment-templates", json=TEST).status_code == 403
