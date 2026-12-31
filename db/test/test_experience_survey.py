"""Candidate experience survey: sent once, answered anonymously, read as totals (0079)."""

from __future__ import annotations

import re

from test_http import apply, login
from test_http import http as http


def run(client):
    from ats.core.experience_survey import send_experience_surveys

    return client.portal.call(send_experience_surveys)


def test_a_survey_is_sent_once_answered_once_and_kept_apart_from_the_person(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    assert (
        client.put(
            "/api/settings/experience-survey",
            json={
                "enabled": True,
                "delay_days": 0,
                "rejected_after_interview_only": False,
            },
        ).status_code
        == 200
    )
    reason = db.execute(
        "select id from reason_code where org_id=%s and code='skills_gap'", (data["org"],)
    ).fetchone()["id"]
    assert (
        client.post(
            f"/api/applications/{application}/reject", json={"reason_code_id": str(reason)}
        ).status_code
        == 200
    )
    run(client)
    run(client)
    mails = db.execute(
        "select subject, body_text from system_email where org_id=%s"
        " and purpose='experience_survey'",
        (data["org"],),
    ).fetchall()
    assert [m["subject"] for m in mails] == ["How was applying to Test?"]
    token = re.search(r"/survey/(\S+)", mails[0]["body_text"]).group(1)

    client.post("/api/auth/logout")
    client.cookies.clear()
    page = client.get(f"/api/surveys/{token}").json()
    assert (page["state"], page["job_title"]) == ("open", "Engineer")
    assert page["brand"]["slug"] == data["slug"]
    assert client.post(f"/api/surveys/{token}", json={"recommend": 11}).status_code == 422
    done = client.post(
        f"/api/surveys/{token}", json={"recommend": 9, "kept_informed": 4, "better": "Reply sooner"}
    )
    assert done.status_code == 200 and done.json()["state"] == "answered"
    assert client.post(f"/api/surveys/{token}", json={"recommend": 1}).status_code == 409
    login(client, data)
    totals = client.get("/api/experience-survey/report").json()
    assert (totals["invited"], totals["answered"], totals["responses"]) == (1, 1, 1)
    # One response is too few to show anything about it.
    assert totals["groups"][0]["held_back"] and totals["comments"] == []

    columns = {
        r["column_name"]
        for r in db.execute(
            "select column_name from information_schema.columns"
            " where table_name='experience_survey_response'"
        ).fetchall()
    }
    assert not columns & {"application_id", "candidate_id", "invite_id", "created_at"}


def test_totals_hold_back_small_groups(http):
    client, db, data = http
    for moment, score in [("rejected", 3)] * 4 + [("hired", 10)] * 5:
        db.execute(
            "insert into experience_survey_response (org_id, job_id, moment, reached_interview,"
            " submitted_week, recommend, better) values (%s,%s,%s,true,"
            " date_trunc('week', now())::date, %s, 'Clearer dates')",
            (data["org"], data["job"], moment, score),
        )
    login(client, data)
    report = client.get("/api/experience-survey/report").json()
    groups = {g["group"]: g for g in report["groups"]}
    assert report["responses"] == 9 and len(report["comments"]) == 9
    assert groups["all"]["nps"] == round(100 * (5 - 4) / 9)
    assert groups["rejected"]["held_back"] and groups["rejected"]["nps"] is None
    assert groups["hired"]["nps"] == 100


def test_who_is_asked_and_who_may_read(http):
    from test_http import add_member
    from test_requisition_approvals import sign_in_as

    client, db, data = http
    login(client, data)
    reason = db.execute(
        "select id from reason_code where org_id=%s and code='skills_gap'", (data["org"],)
    ).fetchone()["id"]

    def applicant(first):
        response = client.post(
            f"/api/careers/{data['slug']}/jobs/{data['job']}/apply",
            json={
                "first_name": first,
                "last_name": "Survey",
                "email": f"{first.lower()}@example.test",
                "consent_to_processing": True,
            },
        )
        assert response.status_code == 200, response.text
        return response.json()["application_id"]

    def reject(application):
        assert (
            client.post(
                f"/api/applications/{application}/reject", json={"reason_code_id": str(reason)}
            ).status_code
            == 200
        )

    # Turned down before the survey was switched on: never asked.
    before = applicant("Bea")
    reject(before)
    setting = client.put("/api/settings/experience-survey", json={"enabled": True, "delay_days": 0})
    assert setting.json()["enabled"] and setting.json()["rejected_after_interview_only"]
    # Turned down without an interview, while only those interviewed are asked.
    screened = applicant("Cal")
    reject(screened)
    run(client)
    assert (
        db.execute(
            "select count(*) as n from experience_survey_invite where org_id=%s", (data["org"],)
        ).fetchone()["n"]
        == 0
    )

    client.put(
        "/api/settings/experience-survey",
        json={"enabled": True, "delay_days": 0, "rejected_after_interview_only": False},
    )
    run(client)
    invited = db.execute(
        "select a.id from experience_survey_invite v join application a"
        " on a.id = v.application_id where v.org_id=%s",
        (data["org"],),
    ).fetchall()
    assert [str(row["id"]) for row in invited] == [screened]
    # Switching off and on again starts the clock again.
    first_start = client.get("/api/settings/experience-survey").json()["enabled_at"]
    client.put("/api/settings/experience-survey", json={"enabled": False})
    again = client.put("/api/settings/experience-survey", json={"enabled": True})
    assert again.json()["enabled_at"] > first_start

    for role in ("recruiter", "interviewer"):
        email = f"{role}-survey-{data['slug']}@example.test"
        add_member(db, data["org"], role, email)
        sign_in_as(client, email)
        assert (
            client.put("/api/settings/experience-survey", json={"enabled": False}).status_code
            == 403
        )
        expected = 200 if role == "recruiter" else 403
        assert client.get("/api/experience-survey/report").status_code == expected

    # Erasing the candidate takes the invitation; anonymous answers stay.
    sign_in_as(client, data["email"])
    candidate = db.execute(
        "select candidate_id from application where id=%s", (screened,)
    ).fetchone()["candidate_id"]
    request = client.post(
        "/api/privacy/requests", json={"subject_email": "cal@example.test", "kind": "erasure"}
    ).json()
    base = f"/api/privacy/requests/{request['id']}"
    client.patch(base, json={"candidate_id": str(candidate), "status": "in_progress"})
    assert (
        client.post(base + "/erase", json={"confirm_email": "cal@example.test"}).status_code == 200
    )
    assert (
        db.execute(
            "select count(*) as n from experience_survey_invite where org_id=%s", (data["org"],)
        ).fetchone()["n"]
        == 0
    )
