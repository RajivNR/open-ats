"""An accepted offer is a hire, however it was accepted (0101)."""

from __future__ import annotations

import hashlib

from test_http import approve_offer, login
from test_http import http as http
from test_offer_letters import applicant, countersigned_letter, sent_letter


def application_state(db, application):
    return db.execute(
        "select a.status::text as status, s.kind::text as stage"
        " from application a join job_stage s on s.id = a.current_stage_id where a.id = %s",
        (application,),
    ).fetchone()


def hire(db, application):
    return db.execute(
        "select actor_kind::text as actor, actor_user_id, note from decision"
        " where application_id = %s and decision_type = 'hire'",
        (application,),
    ).fetchall()


def sign(client, token):
    client.post("/api/auth/logout")
    client.cookies.clear()
    letter = client.post("/api/offer-signing/view", json={"token": token}).json()
    signed = client.post(
        "/api/offer-signing/sign",
        json={
            "token": token,
            "signer_name": "Ada Lovelace",
            "agree": True,
            "document_sha256": letter["document_sha256"],
        },
    )
    assert signed.status_code == 200, signed.text


def test_the_candidates_signature_hires_them(http):
    client, db, data = http
    application, _offer, _base, token, _ = sent_letter(client, db, data)
    sign(client, token)
    assert dict(application_state(db, application)) == {"status": "hired", "stage": "hired"}
    [made] = hire(db, application)
    assert (made["actor"], made["actor_user_id"]) == ("candidate", None)
    assert made["note"] == "Hired when the offer was accepted."


def test_a_letter_signed_back_hires_only_once_counter_signed(http):
    client, db, data = http
    application, _offer, base, token = countersigned_letter(client, db, data)
    sign(client, token)
    assert application_state(db, application)["status"] == "active"
    assert hire(db, application) == []

    login(client, data)
    copy = client.get(f"{base}/letter/pdf?signed=true")
    signed_back = client.post(
        f"{base}/letter/countersign",
        json={
            "signer_name": "Rae Recruiter",
            "agree": True,
            "document_sha256": hashlib.sha256(copy.content).hexdigest(),
        },
    )
    assert signed_back.status_code == 200, signed_back.text
    assert application_state(db, application)["status"] == "hired"
    [made] = hire(db, application)
    assert (made["actor"], made["actor_user_id"]) == ("user", data["user"])


def test_an_acceptance_the_team_records_is_the_hire_too(http):
    client, db, data = http
    login(client, data)
    application = applicant(client, data, "ada@example.test")
    offer = client.post(
        f"/api/applications/{application}/offers",
        json={"base_salary": "85000", "currency": "GBP", "pay_interval": "year"},
    ).json()["id"]
    actions = f"/api/applications/{application}/offers/{offer}/actions"
    client.post(actions, json={"expected_status": "draft", "action": "submit"})
    approve_offer(client, db, data, actions)
    for expected, action in (("approved", "extend"), ("extended", "accept")):
        done = client.post(actions, json={"expected_status": expected, "action": action})
        assert done.status_code == 200, done.text
    assert application_state(db, application)["status"] == "hired"
    [made] = hire(db, application)
    assert (made["actor"], made["actor_user_id"]) == ("user", data["user"])
    # The offer itself stays accepted.
    assert client.get(f"/api/applications/{application}/offers").json()[0]["status"] == "accepted"
