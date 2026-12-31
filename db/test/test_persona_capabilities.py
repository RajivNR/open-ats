"""Resource-specific UI capabilities and interview feedback authorisation."""

import psycopg
import pytest
from test_http import PASSWORD, add_member
from test_http import http as http
from test_overview import apply_as, book


def sign_in(client, email):
    client.post("/api/auth/logout")
    client.cookies.clear()
    result = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert result.status_code == 200


@pytest.mark.parametrize(
    "role", ["owner", "admin", "recruiter", "hiring_manager", "interviewer", "limited"]
)
def test_job_visibility_does_not_allow_non_panel_feedback(http, role):
    client, db, data = http
    application = apply_as(client, data, "Audit", f"{role}@scorecard.test")
    interview = book(db, data, application, None, when="-2 days", status="completed")
    email = f"{role}-{data['slug']}@example.test"
    actor = add_member(db, data["org"], role, email)
    db.execute(
        "insert into job_team_member(org_id,job_id,user_id,role) values(%s,%s,%s,'observer')",
        (data["org"], data["job"], actor),
    )
    sign_in(client, email)
    base = f"/api/applications/{application}/interviews/{interview}"
    rows = client.get(f"/api/applications/{application}/interviews")
    assert rows.status_code == 200
    assert rows.json()[0]["can_submit_feedback"] is False
    denied = client.post(base + "/scorecard", json={"overall": "yes", "responses": []})
    assert denied.status_code == 403
    template = db.execute(
        "select id from scorecard_template where org_id=%s limit 1", (data["org"],)
    ).fetchone()["id"]
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.transaction():
            db.execute(
                "select set_config('ats.org_id',%s,true),set_config('ats.user_id',%s,true)",
                (str(data["org"]), str(actor)),
            )
            db.execute("set local role ats_app")
            db.execute(
                "insert into scorecard(org_id,application_id,interview_id,template_id,"
                "submitted_by,overall,submitted_at) values(%s,%s,%s,%s,%s,'yes',now())",
                (data["org"], application, interview, template, actor),
            )


@pytest.mark.parametrize("seat", ["interviewer", "shadow"])
def test_assigned_feedback_is_available_only_after_start_and_revokes(http, seat):
    client, db, data = http
    application = apply_as(client, data, "Panel", f"{seat}@panel.test")
    email = f"{seat}-{data['slug']}@example.test"
    actor = add_member(db, data["org"], "interviewer", email)
    interview = book(db, data, application, actor, when="1 day", role=seat)
    sign_in(client, email)
    path = f"/api/applications/{application}/interviews"
    assert client.get(path).json()[0]["can_submit_feedback"] is False
    db.execute(
        "update interview set scheduled_start=now()-interval '2 hours',"
        "scheduled_end=now()-interval '1 hour' where id=%s",
        (interview,),
    )
    assert client.get(path).json()[0]["can_submit_feedback"] is True
    db.execute(
        "delete from interview_participant where interview_id=%s and user_id=%s", (interview, actor)
    )
    assert client.get(path).status_code == 403
    assert client.post(f"{path}/{interview}/scorecard", json={"overall": "yes"}).status_code == 403


def test_profile_and_overview_capabilities_match_observer_access(http):
    client, db, data = http
    application = apply_as(client, data, "Observer", "candidate@observer.test")
    candidate = db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]
    email = f"recruiter-{data['slug']}@example.test"
    actor = add_member(db, data["org"], "recruiter", email)
    db.execute(
        "insert into job_team_member(org_id,job_id,user_id,role) values(%s,%s,%s,'observer')",
        (data["org"], data["job"], actor),
    )
    sign_in(client, email)
    profile = client.get(f"/api/candidates/{candidate}/profile").json()
    assert profile["can_edit"] is False and profile["can_message"] is False
    assert profile["applications"][0]["can_schedule"] is False
    assert client.get("/api/overview").json()["can_schedule_interviews"] is False
    db.execute("update job_team_member set role='recruiter' where user_id=%s", (actor,))
    profile = client.get(f"/api/candidates/{candidate}/profile").json()
    assert profile["can_edit"] is True and profile["can_message"] is True
    assert profile["applications"][0]["can_schedule"] is True
    assert client.get("/api/overview").json()["can_schedule_interviews"] is True


@pytest.mark.parametrize("seat", ["interviewer", "shadow"])
def test_eligible_panel_member_can_submit_real_feedback(http, seat):
    client, db, data = http
    application = apply_as(client, data, "Eligible", f"eligible-{seat}@panel.test")
    email = f"eligible-{seat}-{data['slug']}@example.test"
    actor = add_member(db, data["org"], "interviewer", email)
    interview = book(db, data, application, actor, when="-2 days", status="completed", role=seat)
    sign_in(client, email)
    base = f"/api/applications/{application}/interviews/{interview}"
    attributes = client.get(base + "/scorecard-attributes").json()
    responses = []
    for attribute in attributes:
        field, value = {
            "rating": ("rating", attribute["scale_min"]),
            "yes_no": ("bool_value", True),
            "text": ("text_value", "Observed evidence"),
        }[attribute["kind"]]
        responses.append({"attribute_id": attribute["id"], field: value})
    submitted = client.post(base + "/scorecard", json={"overall": "yes", "responses": responses})
    assert submitted.status_code == 201, submitted.text
