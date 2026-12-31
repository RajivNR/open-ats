"""Offer approval chains chosen by rules, decided in turn (0095)."""

from __future__ import annotations

from test_http import add_member, apply, login
from test_http import http as http
from test_requisition_approvals import sign_in_as


def draft_offer(client, application, base=90000, currency="GBP"):
    made = client.post(f"/api/applications/{application}/offers",
                       json={"base_salary": base, "currency": currency, "pay_interval": "year"})
    assert made.status_code == 201, made.text
    return made.json()["id"]


def act(client, application, offer, expected, action, **extra):
    return client.post(f"/api/applications/{application}/offers/{offer}/actions",
                       json={"expected_status": expected, "action": action, **extra})


def people(db, data):
    found = {}
    for key, role, name in (("hm", "hiring_manager", "Hana Manager"),
                            ("fin", "limited", "Fran Finance"),
                            ("rec", "recruiter", "Riley Recruiter")):
        email = f"{key}-{data['slug']}@example.test"
        found[key] = str(add_member(db, data["org"], role, email, name))
        found[f"{key}_email"] = email
    db.execute("update job set hiring_manager_id = %s where id = %s", (found["hm"], data["job"]))
    db.execute(
        "insert into job_team_member (org_id, job_id, user_id, role)"
        " values (%s, %s, %s, 'recruiter')",
        (data["org"], data["job"], found["rec"]),
    )
    return found


def test_a_chain_is_built_from_the_rules_and_decided_in_turn(http):
    client, db, data = http
    application = apply(client, data)
    who = people(db, data)
    login(client, data)
    saved = client.put("/api/settings/offer-approvals", json={"rules": [
        {"approver_kind": "hiring_manager"},
        {"label": "Finance", "approver_kind": "member", "approver_id": who["fin"],
         "min_base_salary": 80000, "currency": "GBP"},
        # The author never approves their own offer: this step drops out for Riley's offers.
        {"approver_kind": "member", "approver_id": who["rec"]},
    ]})
    assert saved.status_code == 200, saved.text
    assert [(r["position"], r["approver_name"]) for r in saved.json()] == [
        (1, None), (2, "Fran Finance"), (3, "Riley Recruiter")]
    assert client.put("/api/settings/offer-approvals", json={"rules": [
        {"approver_kind": "member", "approver_id": who["fin"], "min_base_salary": 10}]}
    ).status_code == 422

    sign_in_as(client, who["rec_email"])
    offer = draft_offer(client, application)
    submitted = act(client, application, offer, "draft", "submit")
    assert submitted.status_code == 200, submitted.text
    steps = submitted.json()["approval_steps"]
    assert [(s["label"], s["approver_id"], s["current"]) for s in steps] == [
        ("Hiring manager", who["hm"], True), ("Finance", who["fin"], False)]
    # Nobody approves out of turn, and the old single approval is closed to a chain.
    sign_in_as(client, data["email"])
    assert act(client, application, offer, "pending_approval", "approve").status_code == 409
    sign_in_as(client, who["fin_email"])
    assert client.get("/api/approvals/offers").json() == []
    early = client.post(f"/api/approvals/offers/{offer}/decide", json={"approve": True})
    assert early.status_code == 403

    # The hiring manager's turn, then finance's; the queue shows only whose turn it is.
    sign_in_as(client, who["hm_email"])
    [mine] = client.get("/api/approvals/offers").json()
    assert (mine["step_position"], mine["steps"], mine["chained"]) == (1, 2, True)
    assert mine["candidate_name"] == "Ada Lovelace" and mine["base_salary"] == 90000
    assert client.post(f"/api/approvals/offers/{offer}/decide",
                       json={"approve": True}).json() == {"outcome": "next"}
    sign_in_as(client, who["fin_email"])
    [theirs] = client.get("/api/approvals/offers").json()
    assert theirs["step_label"] == "Finance"
    assert client.post(f"/api/approvals/offers/{offer}/decide",
                       json={"approve": False}).status_code == 409
    back = client.post(f"/api/approvals/offers/{offer}/decide",
                       json={"approve": False, "note": "Above the band; 85k max"})
    assert back.json() == {"outcome": "sent_back"}

    # Sent back to draft; revised, resubmitted, approved by both.
    sign_in_as(client, who["rec_email"])
    edited = client.put(f"/api/applications/{application}/offers/{offer}",
                        json={"base_salary": 85000, "currency": "GBP", "pay_interval": "year",
                              "reason": "Within the band"})
    assert edited.status_code == 200, edited.text
    assert act(client, application, offer, "draft", "submit").status_code == 200
    for email in (who["hm_email"], who["fin_email"]):
        sign_in_as(client, email)
        client.post(f"/api/approvals/offers/{offer}/decide", json={"approve": True, "note": "OK"})
    sign_in_as(client, who["rec_email"])
    [row] = client.get(f"/api/applications/{application}/offers").json()
    assert row["status"] == "approved" and row["approved_by"] == who["fin"]
    assert [s["status"] for s in row["approval_steps"]] == ["approved", "approved"]


def test_a_threshold_and_a_department_decide_who_is_asked(http):
    client, db, data = http
    application = apply(client, data)
    who = people(db, data)
    login(client, data)
    client.put("/api/settings/offer-approvals", json={"rules": [
        {"label": "Finance", "approver_kind": "member", "approver_id": who["fin"],
         "min_base_salary": 100000, "currency": "GBP"},
    ]})
    offer = draft_offer(client, application, base=90000)
    # Below the threshold, no step applies: any other administrator approves, as before.
    submitted = act(client, application, offer, "draft", "submit").json()
    assert submitted["approval_steps"] == []
    sign_in_as(client, who["fin_email"])
    assert client.get("/api/approvals/offers").json() == []


def test_approvers_are_told_when_it_is_their_turn(http):
    from ats.core.team_notices import send_team_notices

    client, db, data = http
    application = apply(client, data)
    who = people(db, data)
    login(client, data)
    client.put("/api/settings/offer-approvals", json={"rules": [
        {"approver_kind": "hiring_manager"},
        {"label": "Finance", "approver_kind": "member", "approver_id": who["fin"]}]})
    offer = draft_offer(client, application)
    act(client, application, offer, "draft", "submit")
    client.portal.call(send_team_notices)
    told = db.execute(
        "select to_address::text as to_address, subject from system_email"
        " where org_id = %s and purpose = 'team_notice' order by created_at",
        (data["org"],),
    ).fetchall()
    # Only the hiring manager, whose turn it is: not every administrator.
    assert [t["to_address"] for t in told] == [who["hm_email"]]
    assert told[0]["subject"] == "Offer to approve: Ada Lovelace, Engineer"

    # A day later it is still theirs: a reminder, once.
    db.execute("update offer_approval_step set turn_started_at = now() - interval '25 hours'"
               " where offer_id = %s and position = 1", (offer,))
    client.portal.call(send_team_notices)
    client.portal.call(send_team_notices)
    subjects = [r["subject"] for r in db.execute(
        "select subject from system_email where org_id = %s and purpose = 'team_notice'"
        " order by created_at", (data["org"],)).fetchall()]
    assert subjects == ["Offer to approve: Ada Lovelace, Engineer",
                        "Reminder: offer to approve: Ada Lovelace, Engineer"]
