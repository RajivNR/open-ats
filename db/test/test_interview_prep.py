"""Preparing the candidate, and the adjustments they ask for (0094)."""

from __future__ import annotations

import datetime as dt

from test_candidate_portal import enter_portal
from test_http import add_member, apply, login
from test_http import http as http
from test_invites import rows
from test_requisition_approvals import sign_in_as


def ahead(days=3):
    start = (dt.datetime.now(dt.UTC) + dt.timedelta(days=days)).replace(
        hour=10, minute=0, second=0, microsecond=0
    )
    return start, start + dt.timedelta(hours=1)


def test_the_candidate_is_told_whom_they_meet_and_what_to_prepare(http):
    client, db, data = http
    application = apply(client, data)
    ivy = add_member(db, data["org"], "interviewer", f"ivy-{data['slug']}@example.test", "Ivy Lee")
    login(client, data)
    sign_in_as(client, f"ivy-{data['slug']}@example.test")
    assert client.put(
        "/api/account/profile", json={"job_title": "  Engineering Manager "}
    ).json() == {"job_title": "Engineering Manager"}
    assert client.get("/api/account/profile").json()["job_title"] == "Engineering Manager"
    sign_in_as(client, data["email"])
    start, end = ahead()
    made = client.post(
        f"/api/applications/{application}/interviews",
        json={
            "kind": "technical",
            "title": "Systems design",
            "scheduled_start": start.isoformat(),
            "scheduled_end": end.isoformat(),
            "participant_user_ids": [str(ivy)],
            "send_invites": True,
            "prep_notes": "Bring a laptop; we will pair on a small task.",
        },
    )
    assert made.status_code == 201, made.text
    interview = made.json()[0]
    assert interview["prep_notes"] == "Bring a laptop; we will pair on a small task."
    candidate = next(r for r in rows(db, interview["id"]) if r["kind"] == "candidate")
    assert "You will meet Ivy Lee (Engineering Manager)." in candidate["body_text"]
    assert "To prepare: Bring a laptop" in candidate["body_text"]
    assert f"/careers/{data['slug']}/portal" in candidate["body_text"]
    changed = client.patch(
        f"/api/applications/{application}/interviews/{interview['id']}",
        json={"prep_notes": "Nothing to bring."},
    )
    assert changed.json()[0]["prep_notes"] == "Nothing to bring."

    # In the portal, the same: who, and what to prepare.
    enter_portal(client, db, data, "ada@example.test")
    [portal] = client.get("/api/portal/me").json()["interviews"]
    assert portal["panel"] == [{"name": "Ivy Lee", "job_title": "Engineering Manager"}]
    assert portal["prep_notes"] == "Nothing to bring." and portal["adjustments"] == []


def test_a_candidate_asks_for_an_adjustment_and_the_team_acknowledges_it(http):
    client, db, data = http
    application = apply(client, data)
    recruiter = add_member(
        db, data["org"], "recruiter", f"rita-{data['slug']}@example.test", "Rita Recruiter"
    )
    db.execute(
        "insert into job_team_member (org_id, job_id, user_id, role)"
        " values (%s, %s, %s, 'recruiter')",
        (data["org"], data["job"], recruiter),
    )
    login(client, data)
    start, end = ahead()
    interview = client.post(
        f"/api/applications/{application}/interviews",
        json={
            "kind": "onsite",
            "title": "Onsite",
            "scheduled_start": start.isoformat(),
            "scheduled_end": end.isoformat(),
        },
    ).json()[0]

    enter_portal(client, db, data, "ada@example.test")
    url = f"/api/portal/interviews/{interview['id']}/adjustments"
    assert client.post(url, json={"kinds": ["other"]}).status_code == 422
    assert client.post(url, json={"kinds": ["teleport"]}).status_code == 422
    asked = client.post(
        url, json={"kinds": ["step_free_access", "extra_time"], "note": "I use a wheelchair."}
    )
    assert asked.status_code == 200, asked.text
    [mine] = asked.json()["interviews"][0]["adjustments"]
    assert mine["kinds"] == ["step_free_access", "extra_time"]
    assert mine["acknowledged_at"] is None

    # Whoever booked it and the job's recruiter are told.
    told = db.execute(
        "select to_address::text as to_address, subject, body_text from system_email"
        " where org_id = %s and purpose = 'interview_adjustment' order by to_address",
        (data["org"],),
    ).fetchall()
    assert sorted(t["to_address"] for t in told) == sorted(
        [data["email"], f"rita-{data['slug']}@example.test"]
    )
    assert told[0]["subject"] == "Adjustment asked for: Ada Lovelace, Onsite"
    assert "step_free_access, extra_time" in told[0]["body_text"]
    assert '"I use a wheelchair."' in told[0]["body_text"]

    # The team sees it on the interview and acknowledges it.
    sign_in_as(client, data["email"])
    [row] = client.get(f"/api/applications/{application}/interviews").json()
    [adjustment] = row["adjustments"]
    done = client.post(
        f"/api/applications/{application}/interviews/{interview['id']}"
        f"/adjustments/{adjustment['id']}/acknowledge",
        json={"response_note": "Ground floor room, and 30 extra minutes."},
    )
    assert done.status_code == 200, done.text
    acknowledged = done.json()[0]["adjustments"][0]
    assert acknowledged["acknowledged_by_name"] == "Owner"
    enter_portal(client, db, data, "ada@example.test")
    [seen] = client.get("/api/portal/me").json()["interviews"][0]["adjustments"]
    assert seen["acknowledged_at"] and seen["response_note"].startswith("Ground floor")

    # Not for an interview that is not theirs or already past.
    db.execute(
        "update interview set scheduled_start = now() - interval '2 hours',"
        " scheduled_end = now() - interval '1 hour' where id = %s",
        (interview["id"],),
    )
    assert client.post(url, json={"kinds": ["captions"]}).status_code in (403, 404)
