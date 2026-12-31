"""A follow-up closes when what it asks for is done, and the portal shows assignments (0155)."""

from __future__ import annotations

from test_assignments import TASK, anonymous, link_for, send
from test_candidate_portal import candidate_of, enter_portal, scheduled_interview
from test_http import apply, login
from test_http import http as http


def open_follow_ups(db, application):
    rows = db.execute(
        "select title from follow_up_task where application_id = %s and completed_at is null",
        (application,),
    ).fetchall()
    return [row["title"] for row in rows]


def test_answering_a_candidate_settles_their_message(http):
    client, db, data = http
    application = apply(client, data)
    enter_portal(client, db, data, "ada@example.test")
    sent = client.post(
        f"/api/portal/applications/{application}/messages", json={"body": "Any news?"}
    )
    assert sent.status_code == 200, sent.text
    [waiting] = open_follow_ups(db, application)
    assert " wrote about " in waiting

    login(client, data)
    reply = client.post(
        f"/api/candidates/{candidate_of(db, application)}/messages",
        json={"to": ["ada@example.test"], "subject": "Soon", "body_text": "By Friday."},
    )
    assert reply.status_code == 201, reply.text
    assert open_follow_ups(db, application) == []


def test_moving_an_interview_settles_the_request_to_move_it(http):
    client, db, data = http
    application = apply(client, data)
    interview = scheduled_interview(db, data, application)
    enter_portal(client, db, data, "ada@example.test")
    asked = client.post(f"/api/portal/interviews/{interview}/reschedule", json={"note": None})
    assert asked.status_code == 200, asked.text
    assert len(open_follow_ups(db, application)) == 1
    db.execute(
        "update interview set scheduled_start = scheduled_start + interval '1 day',"
        " scheduled_end = scheduled_end + interval '1 day' where id = %s", (interview,))
    assert open_follow_ups(db, application) == []


def test_the_portal_opens_an_assignment_and_reviewing_it_settles_the_follow_up(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    [sent] = send(client, application, **TASK)
    emailed = link_for(db, data["org"])

    anonymous(client)
    portal = enter_portal(client, db, data, "ada@example.test")
    portal = portal if isinstance(portal, dict) else client.get("/api/portal/me").json()
    [item] = portal["assignments"]
    assert item["title"] == TASK["title"] and item["can_open"] and item["submitted_at"] is None
    opened = client.post(f"/api/portal/assignments/{item['id']}/link")
    assert opened.status_code == 200, opened.text
    token = opened.json()["url"].rsplit("/", 1)[1]
    # Both ways in work; opening it in the portal does not end the emailed link.
    for way in (emailed, token):
        assert client.get(f"/api/assignments/respond/{way}").json()["state"] == "open"
    handed = client.post(f"/api/assignments/respond/{token}", data={"answer": "Token bucket."})
    assert handed.status_code == 200, handed.text
    assert client.get("/api/portal/me").json()["assignments"][0]["can_open"] is False
    assert client.post(f"/api/portal/assignments/{item['id']}/link").status_code == 404

    assert open_follow_ups(db, application) == ["Review the assignment: " + TASK["title"]]
    login(client, data)
    reviewed = client.put(
        f"/api/applications/{application}/assignments/{sent['id']}/review",
        json={"recommendation": "yes", "notes": None},
    )
    assert reviewed.status_code == 200, reviewed.text
    assert open_follow_ups(db, application) == []


def test_a_stranger_cannot_open_someone_elses_assignment(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    [sent] = send(client, application, **TASK)
    anonymous(client)
    assert client.post(f"/api/portal/assignments/{sent['id']}/link").status_code == 401
