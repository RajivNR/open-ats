"""Reference checks: referees asked by the team or named by the candidate (migration 0078)."""

from __future__ import annotations

import re

from test_http import add_member, apply, login
from test_http import http as http
from test_requisition_approvals import sign_in_as

RITA = {
    "name": "Rita Referee",
    "email": "rita@example.test",
    "relationship": "Former manager",
    "organization": "Northwind",
}


def link_for(db, address, purpose="reference_request"):
    row = db.execute(
        "select body_text from system_email where to_address = %s and purpose = %s"
        " order by created_at desc limit 1",
        (address, purpose),
    ).fetchone()
    pattern = r"/reference/(\S+)" if purpose == "reference_request" else r"/portal/sign-in#(\S+)"
    return re.search(pattern, row["body_text"]).group(1)


def ask(client, application, **body):
    response = client.post(f"/api/applications/{application}/references", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def anonymous(client):
    client.post("/api/auth/logout")
    client.cookies.clear()


def answers_for(form, **overrides):
    """Every question answered, the choice with "Yes", unless told otherwise."""
    given = {}
    for question in form["questions"]:
        given[question["id"]] = (
            "Yes" if question["kind"] == "choice" else f"About {question['prompt']}"
        )
    given.update(overrides)
    return given


def test_a_referee_the_team_entered_answers_once_and_the_team_reads_it(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    asked = ask(client, application, wanted=1, referees=[RITA])
    [request] = asked
    [referee] = request["referees"]
    assert (referee["status"], referee["email_status"], referee["named_by_candidate"]) == (
        "asked",
        "queued",
        False,
    )
    assert request["notice"] is None
    token = link_for(db, "rita@example.test")
    email = db.execute(
        "select subject, body_text from system_email where to_address = 'rita@example.test'"
    ).fetchone()
    assert email["subject"] == "A reference for Ada Lovelace, from Test"
    assert "Engineer at Test" in email["body_text"]

    anonymous(client)
    form = client.get(f"/api/references/respond/{token}").json()
    assert form["brand"]["slug"] == data["slug"]
    assert (form["state"], form["candidate_name"], form["job_title"], form["referee_name"]) == (
        "open",
        "Ada Lovelace",
        "Engineer",
        "Rita Referee",
    )
    assert len(form["questions"]) == 6
    choice = next(q for q in form["questions"] if q["kind"] == "choice")
    assert choice["options"] == ["Yes", "Maybe", "No"]

    url = f"/api/references/respond/{token}"
    assert (
        client.post(url, json={"consent": False, "answers": answers_for(form)}).status_code == 422
    )
    required = next(q for q in form["questions"] if q["is_required"] and q["kind"] == "text")
    missing = client.post(
        url, json={"consent": True, "answers": answers_for(form, **{required["id"]: " "})}
    )
    assert missing.status_code == 422 and required["prompt"] in missing.json()["detail"]
    wrong = client.post(
        url, json={"consent": True, "answers": answers_for(form, **{choice["id"]: "Sure"})}
    )
    assert wrong.status_code == 422
    done = client.post(url, json={"consent": True, "answers": answers_for(form)})
    assert done.status_code == 200, done.text
    assert done.json()["state"] == "answered" and done.json()["questions"] == []
    assert client.post(url, json={"consent": True, "answers": answers_for(form)}).status_code == 409
    assert client.post(url + "/decline", json={"reason": "Changed my mind"}).status_code == 409
    assert client.get("/api/references/respond/not-a-real-token").status_code == 404

    login(client, data)
    [request] = client.get(f"/api/applications/{application}/references").json()
    [referee] = request["referees"]
    assert referee["status"] == "answered" and referee["responded_at"] is not None
    said = {answer["prompt"]: answer["answer"] for answer in referee["answers"]}
    assert said["Would you work with them again?"] == "Yes"
    assert len(referee["answers"]) == 6
    task = db.execute(
        "select assignee_id, title from follow_up_task where application_id = %s", (application,)
    ).fetchone()
    assert (task["assignee_id"], task["title"]) == (
        data["user"],
        "Read the reference from Rita Referee",
    )

    # Changing the questions later leaves answers as they were asked.
    changed = client.put(
        "/api/settings/reference-questions",
        json={
            "questions": [
                {"prompt": "In one sentence, how was working with them?", "kind": "text"},
            ]
        },
    )
    assert changed.status_code == 200 and len(changed.json()) == 1
    [request] = client.get(f"/api/applications/{application}/references").json()
    assert len(request["referees"][0]["answers"]) == 6


def test_the_candidate_names_referees_in_the_portal(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    ask(client, application, wanted=2, ask_candidate=True, note="Two managers, please.")
    token = link_for(db, "ada@example.test", "reference_candidate")
    request_email = db.execute(
        "select body_text from system_email where purpose = 'reference_candidate'"
        " and to_address = 'ada@example.test'"
    ).fetchone()["body_text"]
    assert "would like 2 references" in request_email and "Two managers, please." in request_email

    anonymous(client)
    assert client.post("/api/portal/session", json={"token": token}).status_code == 200
    [waiting] = client.get("/api/portal/references").json()
    assert (waiting["wanted"], waiting["job_title"], waiting["referees"]) == (2, "Engineer", [])

    named = client.post(f"/api/portal/references/{waiting['id']}/referees", json=RITA)
    assert named.status_code == 200, named.text
    assert named.json()[0]["referees"] == [
        {
            "name": "Rita Referee",
            "relationship": "Former manager",
            "organization": "Northwind",
            "status": "asked",
        }
    ]
    assert (
        "Ada Lovelace is being considered"
        in db.execute(
            "select body_text from system_email where to_address = 'rita@example.test'"
        ).fetchone()["body_text"]
    )
    again = client.post(f"/api/portal/references/{waiting['id']}/referees", json=RITA)
    assert again.status_code == 409
    me = client.post(
        f"/api/portal/references/{waiting['id']}/referees",
        json={"name": "Ada", "email": "ADA@example.test"},
    )
    assert me.status_code == 422

    login(client, data)
    [request] = client.get(f"/api/applications/{application}/references").json()
    assert [(r["name"], r["named_by_candidate"]) for r in request["referees"]] == [
        ("Rita Referee", True)
    ]
    titles = [
        row["title"]
        for row in db.execute(
            "select title from follow_up_task where application_id = %s", (application,)
        ).fetchall()
    ]
    assert "A referee was named: Rita Referee" in titles


def test_declining_withdrawing_and_who_may_see_references(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    [request] = ask(
        client, application, referees=[RITA, {"name": "Sam Second", "email": "sam@example.test"}]
    )
    rita, sam = link_for(db, "rita@example.test"), link_for(db, "sam@example.test")

    anonymous(client)
    declined = client.post(
        f"/api/references/respond/{rita}/decline", json={"reason": "We barely overlapped"}
    )
    assert declined.json()["state"] == "declined"

    login(client, data)
    base = f"/api/applications/{application}/references/{request['id']}"
    by_name = {
        r["name"]: r
        for r in client.get(f"/api/applications/{application}/references").json()[0]["referees"]
    }
    assert (by_name["Rita Referee"]["status"], by_name["Rita Referee"]["declined_reason"]) == (
        "declined",
        "We barely overlapped",
    )
    assert client.post(f"{base}/referees/{by_name['Rita Referee']['id']}/resend").status_code == 409
    resent = client.post(f"{base}/referees/{by_name['Sam Second']['id']}/resend")
    assert resent.status_code == 200
    fresh = link_for(db, "sam@example.test")
    assert fresh != sam
    assert client.get(f"/api/references/respond/{sam}").status_code == 404

    withdrawn = client.post(f"{base}/cancel")
    assert withdrawn.status_code == 200
    assert {r["status"] for r in withdrawn.json()[0]["referees"]} == {"declined", "withdrawn"}
    anonymous(client)
    page = client.get(f"/api/references/respond/{fresh}").json()
    assert page["state"] == "withdrawn" and page["candidate_name"] is None
    queued = db.execute(
        "select count(*) as n from system_email where to_address = 'sam@example.test'"
        " and status = 'queued'"
    ).fetchone()["n"]
    assert queued == 0

    # Only people who manage the job read references or change the questions.
    for role in ("interviewer", "recruiter"):
        email = f"{role}-{data['slug']}@example.test"
        member = add_member(db, data["org"], role, email)
        db.execute(
            "insert into job_team_member (org_id, job_id, user_id, role) values (%s,%s,%s,%s)",
            (data["org"], data["job"], member, "interviewer"),
        )
        sign_in_as(client, email)
        assert client.get(f"/api/applications/{application}/references").status_code == 403
        assert (
            client.put(
                "/api/settings/reference-questions", json={"questions": [{"prompt": "Anything?"}]}
            ).status_code
            == 403
        )
    login(client, data)
    bad = client.put(
        "/api/settings/reference-questions",
        json={"questions": [{"prompt": "Pick one", "kind": "choice", "options": ["Only"]}]},
    )
    assert bad.status_code == 422


def test_erasing_the_candidate_erases_their_references(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    ask(client, application, referees=[RITA])
    token = link_for(db, "rita@example.test")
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
    assert client.get(f"/api/applications/{application}/references").json() == []
    assert (
        db.execute(
            "select count(*) as n from referee where email = 'rita@example.test' and org_id = %s",
            (data["org"],),
        ).fetchone()["n"]
        == 0
    )
    anonymous(client)
    assert client.get(f"/api/references/respond/{token}").status_code == 404
