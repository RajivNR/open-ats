"""An offer's history through its negotiation, and how offers end (0095)."""

from __future__ import annotations

from test_http import add_member, apply, approve_offer, login
from test_http import http as http
from test_offer_chains import act, draft_offer
from test_requisition_approvals import sign_in_as


def history(client, application, offer):
    response = client.get(f"/api/applications/{application}/offers/{offer}/history")
    assert response.status_code == 200, response.text
    return response.json()


def test_every_change_ask_and_outcome_is_kept_in_order(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    offer = draft_offer(client, application, base=90000)
    actions = f"/api/applications/{application}/offers/{offer}/actions"
    client.put(f"/api/applications/{application}/offers/{offer}",
               json={"base_salary": 92000, "currency": "GBP", "pay_interval": "year",
                     "start_date": "2026-12-01", "reason": "Matched the band midpoint"})
    act(client, application, offer, "draft", "submit")
    approve_offer(client, db, data, actions)
    assert act(client, application, offer, "approved", "extend").status_code == 200

    # The candidate comes back: recorded, and the offer returned to draft to revise.
    asked = client.post(f"/api/applications/{application}/offers/{offer}/asks",
                        json={"ask": "Has a competing offer at 100k", "base_salary": 100000,
                              "revise": True})
    assert asked.status_code == 200, asked.text
    assert asked.json()["status"] == "draft"
    client.put(f"/api/applications/{application}/offers/{offer}",
               json={"base_salary": 97000, "currency": "GBP", "pay_interval": "year",
                     "start_date": "2026-12-01", "reason": "Met halfway"})

    events = history(client, application, offer)
    assert [e["kind"] for e in events] == [
        "drafted", "revised", "submitted", "approved", "extended", "candidate_asked",
        "returned_to_draft", "revised"]
    first_revision = events[1]
    assert first_revision["note"] == "Matched the band midpoint"
    assert {c["field"] for c in first_revision["changes"]} == {"base_salary", "start_date"}
    salary = next(c for c in first_revision["changes"] if c["field"] == "base_salary")
    assert (float(salary["from"]), float(salary["to"])) == (90000, 92000)
    ask = events[5]
    assert ask["note"] == "Has a competing offer at 100k" and ask["actor_name"] == "Owner"
    assert ask["changes"][0]["field"] == "base_salary" and ask["changes"][0]["to"] == "100000"
    assert events[6]["note"] == "To revise after the candidate's ask"
    assert events[-1]["note"] == "Met halfway"

    # Asks only once the offer is on its way.
    assert client.post(f"/api/applications/{application}/offers/{offer}/asks",
                       json={"ask": "Too early"}).status_code == 409


def test_how_offers_end_over_a_period(http):
    client, db, data = http
    login(client, data)
    reason = db.execute(
        "select id from reason_code where org_id = %s and category = 'offer_declined' limit 1",
        (data["org"],),
    ).fetchone()["id"]
    label = db.execute("select label from reason_code where id = %s", (reason,)).fetchone()["label"]
    outcomes = []
    for index, outcome in enumerate(("accept", "decline", "accept", None)):
        response = client.post(
            f"/api/careers/{data['slug']}/jobs/{data['job']}/apply",
            json={"first_name": f"P{index}", "last_name": "Offer", "consent_to_processing": True,
                  "email": f"p{index}.offer@example.test"},
        )
        application = response.json()["application_id"]
        offer = draft_offer(client, application)
        actions = f"/api/applications/{application}/offers/{offer}/actions"
        act(client, application, offer, "draft", "submit")
        approve_offer(client, db, data, actions)
        if outcome:
            act(client, application, offer, "approved", "extend")
            extra = {"reason_code_id": str(reason)} if outcome == "decline" else {}
            done = act(client, application, offer, "extended", outcome, **extra)
            assert done.status_code == 200, done.text
        outcomes.append(outcome)
    insights = client.get("/api/offers/insights", params={"days": 30})
    assert insights.status_code == 200, insights.text
    body = insights.json()
    assert (body["made"], body["accepted"], body["declined"], body["still_open"]) == (4, 2, 1, 1)
    assert body["acceptance_rate"] == 0.667 and body["median_days_to_answer"] == 0.0
    assert body["decline_reasons"] == [{"label": label, "count": 1}]

    # Not for someone who does not manage people.
    email = f"interviewer-{data['slug']}@example.test"
    add_member(db, data["org"], "interviewer", email)
    sign_in_as(client, email)
    assert client.get("/api/offers/insights").status_code == 403
