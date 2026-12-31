"""The voluntary equal opportunity survey and the diversity report (migration 0125)."""

from __future__ import annotations

from test_http import PASSWORD, add_member, login
from test_http import http as http


def apply_as(client, data, email):
    response = client.post(
        f"/api/careers/{data['slug']}/jobs/{data['job']}/apply",
        json={
            "first_name": "A",
            "last_name": email.split("@")[0],
            "email": email,
            "consent_to_processing": True,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def switch_on(client):
    saved = client.put(
        "/api/settings/eeo-survey",
        json={
            "enabled": True,
            "intro": "Optional, and never seen by the people deciding.",
            "questions": [
                {"key": "gender", "label": "Your gender", "options": ["Woman", "Man", "Non-binary"]}
            ],
        },
    )
    assert saved.status_code == 200, saved.text


def test_the_survey_is_offered_only_when_on_and_answered_once(http):
    client, db, data = http
    client.cookies.clear()
    assert apply_as(client, data, "off@example.test")["survey_token"] is None
    assert client.get(f"/api/careers/{data['slug']}/eeo-survey").json() is None

    login(client, data)
    switch_on(client)
    client.cookies.clear()
    survey = client.get(f"/api/careers/{data['slug']}/eeo-survey").json()
    assert survey["questions"][0]["options"] == ["Woman", "Man", "Non-binary"]
    token = apply_as(client, data, "on@example.test")["survey_token"]
    assert token
    wrong = client.post(
        "/api/careers/eeo-survey", json={"token": token, "answers": {"gender": "Robot"}}
    )
    assert wrong.status_code == 422
    ok = client.post(
        "/api/careers/eeo-survey", json={"token": token, "answers": {"gender": "Woman"}}
    )
    assert ok.status_code == 204
    again = client.post(
        "/api/careers/eeo-survey", json={"token": token, "answers": {"gender": "Man"}}
    )
    assert again.status_code == 410
    row = db.execute(
        "select gender, declined from eeo_response e"
        " join application a on a.id = e.application_id"
        " join candidate_email m on m.candidate_id = a.candidate_id"
        " where m.email = 'on@example.test'"
    ).fetchone()
    assert row["gender"] == "Woman" and row["declined"] is False


def test_the_report_is_for_people_with_access_and_hides_small_groups(http):
    client, db, data = http
    login(client, data)
    switch_on(client)
    client.cookies.clear()
    for n in range(6):
        token = apply_as(client, data, f"w{n}@example.test")["survey_token"]
        client.post(
            "/api/careers/eeo-survey", json={"token": token, "answers": {"gender": "Woman"}}
        )
    for n in range(2):
        token = apply_as(client, data, f"m{n}@example.test")["survey_token"]
        client.post("/api/careers/eeo-survey", json={"token": token, "answers": {"gender": "Man"}})
    token = apply_as(client, data, "d@example.test")["survey_token"]
    client.post("/api/careers/eeo-survey", json={"token": token, "declined": True})

    login(client, data)
    refused = client.get("/api/diversity/report")
    assert refused.status_code == 403
    db.execute("update membership set can_view_eeo = true where user_id = %s", (data["user"],))
    login(client, data)
    report = client.get("/api/diversity/report").json()
    assert report["total_applications"] == 9 and report["answered"] == 8 and report["declined"] == 1
    [gender] = report["dimensions"]
    groups = {g["group"]: g for g in gender["groups"]}
    assert groups["Woman"]["applied"] == 6 and groups["Woman"]["suppressed"] is False
    assert groups["Man"]["applied"] is None and groups["Man"]["suppressed"] is True
    assert groups["Not answered"]["suppressed"] is True

    add_member(db, data["org"], "recruiter", "rec@diversity.test")
    client.cookies.clear()
    client.post("/api/auth/login", json={"email": "rec@diversity.test", "password": PASSWORD})
    assert client.get("/api/diversity/report").status_code == 403
