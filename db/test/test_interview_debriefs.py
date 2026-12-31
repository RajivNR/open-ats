"""Debriefs: independent feedback, the panel side by side, votes and the decision (0094)."""

from __future__ import annotations

from test_http import add_member, apply, login
from test_http import http as http
from test_requisition_approvals import sign_in_as


def panel_interview(client, db, data, application, title, members):
    response = client.post(
        f"/api/applications/{application}/interviews",
        json={
            "kind": "technical",
            "title": title,
            "scheduled_start": "2026-09-01T09:00:00Z",
            "scheduled_end": "2026-09-01T10:00:00Z",
            "participant_user_ids": members,
        },
    )
    assert response.status_code == 201, response.text
    return next(i for i in response.json() if i["title"] == title)["id"]


def send_feedback(client, application, interview, overall, ratings):
    attributes = client.get(
        f"/api/applications/{application}/interviews/{interview}/scorecard-attributes"
    ).json()
    responses = [
        {"attribute_id": a["id"], "rating": ratings.get(a["name"], 3)}
        for a in attributes
        if a["kind"] == "rating"
    ]
    sent = client.post(
        f"/api/applications/{application}/interviews/{interview}/scorecard",
        json={"overall": overall, "summary": f"{overall} from me", "responses": responses},
    )
    assert sent.status_code == 201, sent.text
    return sent.json()["id"]


def setting_up(client, db, data):
    application = apply(client, data)
    people = {}
    for key, name in (("ivy", "Ivy Interviewer"), ("ian", "Ian Interviewer")):
        email = f"{key}-{data['slug']}@example.test"
        people[key] = str(add_member(db, data["org"], "interviewer", email, name))
        people[f"{key}_email"] = email
        db.execute(
            "insert into job_team_member (org_id, job_id, user_id, role)"
            " values (%s, %s, %s, 'interviewer')",
            (data["org"], data["job"], people[key]),
        )
    login(client, data)
    people["systems"] = panel_interview(client, db, data, application, "Systems", [people["ivy"]])
    people["culture"] = panel_interview(client, db, data, application, "Culture", [people["ian"]])
    return application, people


def test_nobody_reads_the_panel_before_writing_their_own(http):
    client, db, data = http
    application, people = setting_up(client, db, data)
    sign_in_as(client, people["ivy_email"])
    mine = send_feedback(
        client, application, people["systems"], "strong_yes", {"Role competency": 4}
    )

    # Ian still owes his: he sees that Ivy sent hers, not what it says.
    sign_in_as(client, people["ian_email"])
    interviews = client.get(f"/api/applications/{application}/interviews").json()
    [ivys] = next(i for i in interviews if i["title"] == "Systems")["scorecards"]
    assert ivys["hidden"] and ivys["overall"] is None and ivys["summary"] is None
    refused = client.get(
        f"/api/applications/{application}/interviews/{people['systems']}/scorecards/{mine}"
    )
    assert refused.status_code == 403
    locked = client.get(f"/api/applications/{application}/debrief").json()
    assert locked["locked"] and locked["verdicts"] == [] and locked["criteria"] == []
    assert locked["owed"] == [{"interview_id": people["culture"], "title": "Culture"}]
    assert (
        client.put(
            f"/api/applications/{application}/debrief/vote", json={"vote": "yes"}
        ).status_code
        == 403
    )

    # Once his is in, he reads everyone's.
    send_feedback(client, application, people["culture"], "no", {"Role competency": 1})
    interviews = client.get(f"/api/applications/{application}/interviews").json()
    [ivys] = next(i for i in interviews if i["title"] == "Systems")["scorecards"]
    assert not ivys["hidden"] and ivys["overall"] == "strong_yes"


def test_the_debrief_shows_where_the_panel_disagrees_and_records_the_decision(http):
    client, db, data = http
    application, people = setting_up(client, db, data)
    sign_in_as(client, people["ivy_email"])
    send_feedback(
        client,
        application,
        people["systems"],
        "strong_yes",
        {"Role competency": 4, "Communication": 3},
    )
    sign_in_as(client, people["ian_email"])
    send_feedback(
        client, application, people["culture"], "no", {"Role competency": 1, "Communication": 3}
    )
    voted = client.put(
        f"/api/applications/{application}/debrief/vote",
        json={"vote": "no", "note": "Not enough depth"},
    )
    assert voted.status_code == 200, voted.text

    sign_in_as(client, data["email"])
    body = client.get(f"/api/applications/{application}/debrief").json()
    assert not body["locked"] and body["candidate_name"] == "Ada Lovelace"
    assert [v["interview_title"] for v in body["verdicts"]] == ["Systems", "Culture"]
    competency = next(c for c in body["criteria"] if c["name"] == "Role competency")
    assert competency["split"] and [c["rating"] for c in competency["cells"]] == [4, 1]
    assert competency["cells"][0]["scale_max"] == 4
    communication = next(c for c in body["criteria"] if c["name"] == "Communication")
    assert not communication["split"]
    assert body["disagreements"] == [
        "Overall, 1 for and 1 against.",
        "Role competency: rated from 1 to 4.",
    ]
    assert body["tally"] == {"no": 1} and body["can_decide"] and body["can_vote"]
    assert body["votes"][0]["name"] == "Ian Interviewer"

    # The owner votes too, changes their mind, and the latest vote counts.
    client.put(f"/api/applications/{application}/debrief/vote", json={"vote": "yes"})
    changed = client.put(
        f"/api/applications/{application}/debrief/vote", json={"vote": "strong_yes"}
    ).json()
    assert changed["tally"] == {"no": 1, "strong_yes": 1}
    assert changed["my_vote"]["vote"] == "strong_yes"

    # Deciding is a pipeline move, logged, with the votes kept beside it.
    later = changed["later_stages"][0]
    assert (
        client.post(
            f"/api/applications/{application}/debrief/decision", json={"outcome": "advance"}
        ).status_code
        == 422
    )
    decided = client.post(
        f"/api/applications/{application}/debrief/decision",
        json={"outcome": "advance", "to_stage_id": later["id"], "note": "Strong on systems"},
    )
    assert decided.status_code == 200, decided.text
    after = decided.json()
    assert after["stage_id"] == later["id"] and after["votes"] == []
    [record] = after["decisions"]
    assert record["outcome"] == "advance" and record["tally"] == {"no": 1, "strong_yes": 1}
    assert record["note"] == "Strong on systems" and record["decided_by_name"] == "Owner"
    row = db.execute(
        "select d.decision_type::text as kind, d.note from debrief_decision b"
        " join decision d on d.id = b.decision_id where b.application_id = %s",
        (application,),
    ).fetchone()
    assert row["kind"] == "advance" and row["note"] == "Strong on systems"

    # Only someone who manages the job decides.
    sign_in_as(client, people["ian_email"])
    assert (
        client.post(
            f"/api/applications/{application}/debrief/decision",
            json={"outcome": "hold", "reason_code_id": later["id"]},
        ).status_code
        == 403
    )
    reason = db.execute(
        "select id from reason_code where org_id=%s and code='skills_gap'", (data["org"],)
    ).fetchone()["id"]
    sign_in_as(client, data["email"])
    rejected = client.post(
        f"/api/applications/{application}/debrief/decision",
        json={"outcome": "reject", "reason_code_id": str(reason)},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected" and not rejected.json()["can_decide"]
