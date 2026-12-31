"""Product gaps exercised with real HTTP sessions and PostgreSQL policies."""

import uuid

from test_http import apply, login
from test_http import http as http


def test_scorecard_template_admin_assignment_and_historical_criteria(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    payload = {"name": "Engineering", "attributes": [{"name": "Problem solving"}]}
    response = client.post("/api/settings/scorecards", json=payload)
    assert response.status_code == 201, response.text
    template = response.json()["id"]
    assert client.post("/api/settings/scorecards", json=payload).status_code == 409
    listing = client.get("/api/settings/scorecards").json()
    stage = next(s["id"] for s in listing["stages"] if s["job_id"] == str(data["job"]))
    options = client.get(f"/api/applications/{application}/interview-stages")
    assert options.status_code == 200 and stage in [s["id"] for s in options.json()]
    path = f"/api/settings/scorecards/stages/{stage}"
    assert client.put(path, json={"template_id": template}).status_code == 200
    assert client.put(path, json={"template_id": str(uuid.uuid4())}).status_code == 422
    response = client.post(
        f"/api/applications/{application}/interviews",
        json={
            "kind": "technical",
            "title": "Technical discussion",
            "job_stage_id": stage,
            "scheduled_start": "2026-10-01T09:00:00Z",
            "scheduled_end": "2026-10-01T10:00:00Z",
            "participant_user_ids": [str(data["user"])],
        },
    )
    assert response.status_code == 201, response.text
    interview = response.json()[0]["id"]
    base = f"/api/applications/{application}/interviews/{interview}"
    attrs = client.get(base + "/scorecard-attributes").json()
    assert [a["name"] for a in attrs] == ["Problem solving"]
    result = client.post(
        base + "/scorecard",
        json={
            "overall": "yes",
            "responses": [
                {"attribute_id": attrs[0]["id"], "rating": 3},
            ],
        },
    )
    assert result.status_code == 201, result.text
    changed = {**payload, "attributes": [{"name": "Different criteria"}]}
    assert client.put(f"/api/settings/scorecards/{template}", json=changed).status_code == 409
    assert (
        client.put(
            f"/api/settings/scorecards/{template}", json={**payload, "is_active": False}
        ).status_code
        == 200
    )
    assert client.put(path, json={"template_id": None}).status_code == 200
    assert client.get(base + "/scorecard-attributes").json() == attrs
    calendar = client.get(base + "/calendar")
    assert calendar.status_code == 200 and "text/calendar" in calendar.headers["content-type"]
    assert "BEGIN:VEVENT" in calendar.text and "Technical discussion" in calendar.text
    db.execute("update membership set role='interviewer' where user_id=%s", (data["user"],))
    assert client.get("/api/settings/scorecards").status_code == 403
    assert client.put(path, json={"template_id": template}).status_code == 403
    assert client.post("/api/settings/scorecards", json=payload).status_code == 403


def test_scorecard_templates_reject_invalid_criteria_and_foreign_templates(http):
    client, db, data = http
    login(client, data)
    for attributes in (
        [],
        [{"name": " "}],
        [{"name": "Skill", "scale_min": 4, "scale_max": 2}],
        [{"name": "Skill"}, {"name": "skill"}],
    ):
        assert (
            client.post(
                "/api/settings/scorecards",
                json={
                    "name": "Invalid",
                    "attributes": attributes,
                },
            ).status_code
            == 422
        )
    other = db.execute(
        "insert into organization(name,slug) values('Other',%s) returning id", (uuid.uuid4().hex,)
    ).fetchone()["id"]
    template = db.execute(
        "insert into scorecard_template(org_id,name) values(%s,'Private') returning id", (other,)
    ).fetchone()["id"]
    assert all(
        t["id"] != str(template) for t in client.get("/api/settings/scorecards").json()["templates"]
    )
    assert (
        client.put(
            f"/api/settings/scorecards/{template}",
            json={
                "name": "Overwrite",
                "attributes": [{"name": "Skill"}],
            },
        ).status_code
        == 404
    )


def test_manage_permission_is_reported_where_actions_are_offered(http):
    from test_overview import book

    client, db, data = http
    application = apply(client, data)
    candidate = db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]
    login(client, data)
    assert client.get(f"/api/jobs/{data['job']}/board").json()["can_manage"] is True
    assert client.get(f"/api/jobs/{data['job']}").json()["can_manage"] is True
    profile = client.get(f"/api/candidates/{candidate}/profile").json()
    assert [a["can_manage"] for a in profile["applications"]] == [True]

    # On this applicant's panel: can see the pipeline, cannot act on it.
    db.execute("update membership set role='interviewer' where user_id=%s", (data["user"],))
    book(db, data, application, data["user"], when="1 day")
    board = client.get(f"/api/jobs/{data['job']}/board")
    assert board.status_code == 200 and board.json()["can_manage"] is False
    assert client.get(f"/api/jobs/{data['job']}").json()["can_manage"] is False
    profile = client.get(f"/api/candidates/{candidate}/profile").json()
    assert [a["can_manage"] for a in profile["applications"]] == [False]
