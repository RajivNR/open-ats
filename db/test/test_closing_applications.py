"""When an application closes, its interviews close with it (0100)."""

from __future__ import annotations

import datetime as dt

from test_candidate_portal import enter_portal
from test_http import http as http
from test_http import login
from test_offer_letters import applicant


def run(client):
    from ats.core.invites import cancel_closed_interviews

    return client.portal.call(cancel_closed_interviews)


def book(client, data, application, days, title="Technical interview"):
    start = (dt.datetime.now(dt.UTC) + dt.timedelta(days=days)).replace(microsecond=0)
    made = client.post(
        f"/api/applications/{application}/interviews",
        json={
            "kind": "technical",
            "title": title,
            "scheduled_start": start.isoformat(),
            "scheduled_end": (start + dt.timedelta(hours=1)).isoformat(),
            "timezone": "Europe/London",
            "participant_user_ids": [str(data["user"])],
            "send_invites": True,
        },
    )
    assert made.status_code == 201, made.text
    return next(row["id"] for row in made.json() if row["title"] == title)


def status_of(db, interview):
    return db.execute(
        "select status::text as s from interview where id = %s", (interview,)
    ).fetchone()["s"]


def invites(db, interview):
    return [
        (row["email"], row["method"])
        for row in db.execute(
            "select email::text as email, method::text as method from interview_invite"
            " where interview_id = %s order by created_at, email",
            (interview,),
        ).fetchall()
    ]


def reject(client, db, data, application):
    reason = db.execute(
        "select id from reason_code where org_id = %s and code = 'skills_gap'", (data["org"],)
    ).fetchone()["id"]
    rejected = client.post(
        f"/api/applications/{application}/reject", json={"reason_code_id": str(reason)}
    )
    assert rejected.status_code == 200, rejected.text


def test_rejecting_cancels_the_interviews_still_to_come_and_tells_everyone(http):
    client, db, data = http
    login(client, data)
    application = applicant(client, data, "ada@example.test")
    ahead = book(client, data, application, 3)
    past = book(client, data, application, 3, title="Earlier chat")
    db.execute(
        "update interview set scheduled_start = now() - interval '2 days',"
        " scheduled_end = now() - interval '2 days' + interval '1 hour' where id = %s",
        (past,),
    )
    invited = sorted(invites(db, ahead))
    assert [method for _, method in invited] == ["request", "request"]

    reject(client, db, data, application)
    # The interview ahead is off; one that already happened is history.
    assert status_of(db, ahead) == "cancelled"
    assert status_of(db, past) == "scheduled"
    rows = client.get(f"/api/applications/{application}/interviews").json()
    assert next(r for r in rows if r["id"] == ahead)["cancelled_reason"] == (
        "The application was closed."
    )

    assert run(client) == 2
    cancels = [row for row in invites(db, ahead) if row[1] == "cancel"]
    assert sorted(email for email, _ in cancels) == sorted(email for email, _ in invited)
    assert run(client) == 0


def test_no_interview_is_booked_for_a_closed_application(http):
    client, db, data = http
    login(client, data)
    application = applicant(client, data, "ada@example.test")
    reject(client, db, data, application)
    start = (dt.datetime.now(dt.UTC) + dt.timedelta(days=2)).isoformat()
    refused = client.post(
        f"/api/applications/{application}/interviews",
        json={
            "kind": "technical",
            "title": "Late",
            "scheduled_start": start,
            "timezone": "Europe/London",
        },
    )
    assert refused.status_code == 409
    assert "closed" in refused.json()["detail"]


def test_a_candidate_withdrawing_in_the_portal_tells_the_recruiter(http):
    client, db, data = http
    login(client, data)
    application = applicant(client, data, "ada@example.test")
    ahead = book(client, data, application, 4)
    overview, _ = enter_portal(client, db, data, "ada@example.test")
    timing = next(
        r for r in overview["withdrawal_reasons"] if r["label"] == "Timing or availability"
    )
    withdrawn = client.post(
        f"/api/portal/applications/{application}/withdraw",
        json={"reason_code_id": timing["id"], "note": None},
    )
    assert withdrawn.status_code == 200, withdrawn.text

    assert status_of(db, ahead) == "cancelled"
    [task] = db.execute(
        "select title, assignee_id from follow_up_task where application_id = %s",
        (application,),
    ).fetchall()
    assert task["title"] == "Ada Lovelace withdrew from Engineer (Timing or availability)"
    assert task["assignee_id"] == data["user"]
    assert run(client) == 2


def test_erasing_someone_cancels_the_panels_invitations_without_naming_them(http):
    client, db, data = http
    login(client, data)
    application = applicant(client, data, "ada@example.test")
    ahead = book(client, data, application, 3)
    # Both invitations went out.
    db.execute("update interview_invite set status = 'sent' where interview_id = %s", (ahead,))
    candidate = db.execute(
        "select candidate_id from application where id = %s", (application,)
    ).fetchone()["candidate_id"]
    request = client.post(
        "/api/privacy/requests", json={"subject_email": "ada@example.test", "kind": "erasure"}
    ).json()
    base = f"/api/privacy/requests/{request['id']}"
    client.patch(base, json={"candidate_id": str(candidate), "status": "in_progress"})
    erased = client.post(base + "/erase", json={"confirm_email": "ada@example.test"})
    assert erased.status_code == 200, erased.text

    assert status_of(db, ahead) == "cancelled"
    assert run(client) == 1
    rows = db.execute(
        "select recipient_kind::text as kind, method::text as method, subject, body_text"
        " from interview_invite where interview_id = %s order by created_at",
        (ahead,),
    ).fetchall()
    assert [(r["kind"], r["method"]) for r in rows] == [
        ("interviewer", "request"),
        ("interviewer", "cancel"),
    ]
    assert not any("Ada" in r["subject"] + r["body_text"] for r in rows)
