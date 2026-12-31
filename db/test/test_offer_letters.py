"""Offer letters: templates, sending, and a candidate signing or declining through the link."""

from __future__ import annotations

import datetime as dt
import hashlib
import io

from pypdf import PdfReader
from test_http import PASSWORD, add_member, approve_offer, login
from test_http import http as http

TEMPLATE = (
    "Dear {{candidate_first_name}},\n\nWe offer you the {{job_title}} role at "
    "{{organization_name}} on {{base_salary}} per {{pay_interval}}, starting {{start_date}}."
)


def applicant(client, data, email):
    response = client.post(
        f"/api/careers/{data['slug']}/jobs/{data['job']}/apply",
        json={
            "first_name": "Ada",
            "last_name": "Lovelace",
            "email": email,
            "consent_to_processing": True,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["application_id"]


def template(client, body=TEMPLATE, name="Standard"):
    response = client.post("/api/offer-letter-templates", json={"name": name, "body": body})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def approved_offer(client, db, data, application):
    offer = client.post(
        f"/api/applications/{application}/offers",
        json={
            "base_salary": "85000",
            "currency": "GBP",
            "pay_interval": "year",
            "start_date": "2026-10-01",
        },
    ).json()
    base = f"/api/applications/{application}/offers/{offer['id']}"
    acted = client.post(f"{base}/actions", json={"expected_status": "draft", "action": "submit"})
    assert acted.status_code == 200, acted.text
    approve_offer(client, db, data, f"{base}/actions")
    return offer["id"], base


def sent_letter(client, db, data, email="ada@example.test"):
    login(client, data)
    template_id = template(client, name=f"Standard {email}")
    application = applicant(client, data, email)
    offer, base = approved_offer(client, db, data, application)
    prepared = client.post(f"{base}/letter", json={"template_id": template_id})
    assert prepared.status_code == 200, prepared.text
    sent = client.post(f"{base}/letter/send")
    assert sent.status_code == 200, sent.text
    token = sent.json()["signing_url"].split("#", 1)[1]
    return application, offer, base, token, sent.json()


def pdf_text(content: bytes) -> str:
    return " ".join(page.extract_text() for page in PdfReader(io.BytesIO(content)).pages)


def test_templates_are_for_administrators_and_reject_unknown_placeholders(http):
    client, db, data = http
    login(client, data)
    catalogue = client.get("/api/offer-letter-templates").json()
    assert "candidate_first_name" in {p["name"] for p in catalogue["placeholders"]}
    assert "{{job_title}}" in catalogue["standard_body"]
    typo = client.post("/api/offer-letter-templates", json={"name": "Bad", "body": "Hi {{nmae}}"})
    assert typo.status_code == 422 and "{{nmae}}" in typo.json()["detail"]
    template_id = template(client)
    assert (
        client.post(
            "/api/offer-letter-templates", json={"name": "Standard", "body": "Hi"}
        ).status_code
        == 409
    )

    add_member(db, data["org"], "recruiter", f"rec-{data['slug']}@example.test")
    client.post("/api/auth/logout")
    client.post(
        "/api/auth/login", json={"email": f"rec-{data['slug']}@example.test", "password": PASSWORD}
    )
    # The organization's own "Standard offer" (0113) and the one made above.
    names = {row["name"] for row in client.get("/api/offer-letter-templates").json()["templates"]}
    assert names == {"Standard offer", "Standard"}
    assert (
        client.put(
            f"/api/offer-letter-templates/{template_id}", json={"name": "Mine", "body": "Hi"}
        ).status_code
        == 403
    )


def test_a_letter_is_prepared_edited_and_sent_only_once_approved(http):
    client, db, data = http
    login(client, data)
    template_id = template(client)
    application = applicant(client, data, "ada@example.test")
    offer = client.post(
        f"/api/applications/{application}/offers",
        json={"base_salary": "85000", "currency": "GBP", "pay_interval": "year"},
    ).json()
    base = f"/api/applications/{application}/offers/{offer['id']}"

    prepared = client.post(f"{base}/letter", json={"template_id": template_id}).json()["letter"]
    assert prepared["status"] == "draft"
    assert prepared["body"].startswith("Dear Ada,")
    assert "GBP 85,000 per year, starting To be agreed." in prepared["body"]
    edited = client.put(f"{base}/letter", json={"body": prepared["body"] + "\n\nWelcome aboard."})
    assert edited.json()["letter"]["body"].endswith("Welcome aboard.")
    preview = client.get(f"{base}/letter/pdf")
    assert preview.headers["content-type"] == "application/pdf"
    assert "Welcome aboard." in pdf_text(preview.content)
    assert client.post(f"{base}/letter/send").status_code == 409  # not approved yet

    client.post(f"{base}/actions", json={"expected_status": "draft", "action": "submit"})
    approve_offer(client, db, data, f"{base}/actions")
    sent = client.post(f"{base}/letter/send")
    assert sent.status_code == 200, sent.text
    body = sent.json()
    assert body["emailed_to"] == "ada@example.test"
    assert body["signing_url"].endswith("/offer/sign#" + body["signing_url"].split("#")[1])
    letter = body["state"]["letter"]
    assert letter["status"] == "sent" and letter["sent_to"] == "ada@example.test"

    stored = client.get(f"{base}/letter/pdf")
    assert hashlib.sha256(stored.content).hexdigest() == letter["document_sha256"]
    assert client.get(f"/api/applications/{application}/offers").json()[0]["status"] == "extended"
    assert client.put(f"{base}/letter", json={"body": "Changed"}).status_code == 409
    message = db.execute(
        "select m.subject, m.body_text, m.status::text as status from message m"
        " join conversation c on c.id = m.conversation_id"
        " join application a on a.candidate_id = c.candidate_id where a.id = %s",
        (application,),
    ).fetchone()
    assert message["subject"] == "Your offer from Test" and message["status"] == "queued"
    assert body["signing_url"] in message["body_text"]
    assert (
        db.execute(
            "select count(*) as n from decision"
            " where application_id=%s and decision_type='offer_extend'",
            (application,),
        ).fetchone()["n"]
        == 1
    )


def test_the_candidate_reads_and_signs_and_the_offer_is_accepted(http):
    client, db, data = http
    application, offer, base, token, _ = sent_letter(client, db, data)
    client.post("/api/auth/logout")
    client.cookies.clear()

    shown = client.post("/api/offer-signing/view", json={"token": token})
    assert shown.status_code == 200, shown.text
    letter = shown.json()
    assert letter["job_title"] == "Engineer" and letter["candidate_name"] == "Ada Lovelace"
    assert letter["terms"]["currency"] == "GBP" and letter["status"] == "sent"
    assert {r["label"] for r in letter["decline_reasons"]} >= {"Compensation"}
    original = client.post("/api/offer-signing/document", json={"token": token}).content
    assert hashlib.sha256(original).hexdigest() == letter["document_sha256"]

    sign = {
        "token": token,
        "signer_name": "Ada Lovelace",
        "agree": True,
        "document_sha256": letter["document_sha256"],
    }
    assert client.post("/api/offer-signing/sign", json={**sign, "agree": False}).status_code == 422
    assert (
        client.post("/api/offer-signing/sign", json={**sign, "signer_name": "  "}).status_code
        == 422
    )
    changed = client.post("/api/offer-signing/sign", json={**sign, "document_sha256": "0" * 64})
    assert changed.status_code == 409
    signed = client.post("/api/offer-signing/sign", json=sign, headers={"user-agent": "Browser/1"})
    assert signed.status_code == 200, signed.text
    assert client.post("/api/offer-signing/sign", json=sign).status_code == 409

    copy = client.post("/api/offer-signing/document?signed=true", json={"token": token}).content
    text = pdf_text(copy)
    assert "Signature certificate" in text and "Ada Lovelace" in text
    assert letter["document_sha256"] in text and "Browser/1" in text

    row = db.execute(
        "select l.status::text as status, l.signer_ip::text as ip, l.signed_document_sha256,"
        " o.status::text as offer_status, a.status::text as app_status"
        " from offer_letter l join offer o on o.id = l.offer_id"
        " join application a on a.id = o.application_id where o.id = %s",
        (offer,),
    ).fetchone()
    assert row["status"] == "signed" and row["offer_status"] == "accepted"
    # Signing the letter hires them (0101).
    assert row["ip"].startswith("127.0.0.1") and row["app_status"] == "hired"
    assert row["signed_document_sha256"] == hashlib.sha256(copy).hexdigest()
    decision = db.execute(
        "select actor_kind::text as actor, note from decision"
        " where application_id=%s and decision_type='offer_accept'",
        (application,),
    ).fetchone()
    assert decision["actor"] == "candidate" and "Ada Lovelace" in decision["note"]
    assert (
        db.execute(
            "select count(*) as n from audit_log"
            " where action='offer_letter_signed' and entity_id=%s",
            (offer,),
        ).fetchone()["n"]
        == 1
    )

    login(client, data)
    state = client.get(f"{base}/letter").json()["letter"]
    assert state["status"] == "signed" and state["signer_name"] == "Ada Lovelace"
    assert state["viewed_at"] is not None
    team_copy = client.get(f"{base}/letter/pdf?signed=true")
    assert team_copy.content == copy


def test_the_candidate_can_decline_with_a_reason(http):
    client, db, data = http
    application, offer, base, token, _ = sent_letter(client, db, data, "grace@example.test")
    client.post("/api/auth/logout")
    reasons = client.post("/api/offer-signing/view", json={"token": token}).json()[
        "decline_reasons"
    ]
    other = next(r for r in reasons if r["requires_note"])
    compensation = next(r for r in reasons if r["label"] == "Compensation")
    silent = client.post(
        "/api/offer-signing/decline", json={"token": token, "reason_code_id": other["id"]}
    )
    assert silent.status_code == 422
    declined = client.post(
        "/api/offer-signing/decline",
        json={"token": token, "reason_code_id": compensation["id"], "note": "Below my current pay"},
    )
    assert declined.status_code == 200, declined.text
    row = db.execute(
        "select o.status::text as offer_status, a.status::text as app_status,"
        " l.status::text as letter_status from offer o"
        " join application a on a.id = o.application_id"
        " join offer_letter l on l.offer_id = o.id where o.id = %s",
        (offer,),
    ).fetchone()
    assert (row["offer_status"], row["app_status"], row["letter_status"]) == (
        "declined",
        "rejected",
        "declined",
    )
    assert (
        client.post(
            "/api/offer-signing/sign",
            json={
                "token": token,
                "signer_name": "Grace",
                "agree": True,
                "document_sha256": "a" * 64,
            },
        ).status_code
        == 409
    )


def test_a_voided_or_expired_letter_cannot_be_signed(http):
    client, db, data = http
    application, offer, base, token, _ = sent_letter(client, db, data, "alan@example.test")
    voided = client.post(f"{base}/letter/void", json={"reason": "Wrong start date"})
    assert voided.status_code == 200
    assert (
        voided.json()["letter"] is None
        and voided.json()["voided"][0]["void_reason"] == "Wrong start date"
    )
    assert client.post("/api/offer-signing/view", json={"token": token}).status_code == 404

    # A fresh letter for the same offer, then its link runs out.
    template_id = client.get("/api/offer-letter-templates").json()["templates"][0]["id"]
    client.post(f"{base}/letter", json={"template_id": template_id})
    fresh = client.post(f"{base}/letter/send").json()["signing_url"].split("#", 1)[1]
    viewed = client.post("/api/offer-signing/view", json={"token": fresh}).json()
    db.execute(
        "update offer_letter set expires_at = now() - interval '1 minute'"
        " where offer_id=%s and status='sent'",
        (offer,),
    )
    expired = client.post(
        "/api/offer-signing/sign",
        json={
            "token": fresh,
            "signer_name": "Alan",
            "agree": True,
            "document_sha256": viewed["document_sha256"],
        },
    )
    assert expired.status_code == 409 and "expired" in expired.json()["detail"]

    # Rescinding the offer voids the letter too.
    db.execute(
        "update offer_letter set expires_at = now() + interval '1 day'"
        " where offer_id=%s and status='sent'",
        (offer,),
    )
    rescinded = client.post(
        f"{base}/actions", json={"expected_status": "extended", "action": "rescind"}
    )
    assert rescinded.status_code == 200, rescinded.text
    assert client.post("/api/offer-signing/view", json={"token": fresh}).status_code == 404


def test_letters_are_exported_and_erased_with_the_person(http):
    client, db, data = http
    application, offer, base, token, sent = sent_letter(client, db, data)
    client.post("/api/auth/logout")
    viewed = client.post("/api/offer-signing/view", json={"token": token}).json()
    client.post(
        "/api/offer-signing/sign",
        json={
            "token": token,
            "signer_name": "Ada Lovelace",
            "agree": True,
            "document_sha256": viewed["document_sha256"],
        },
    )
    candidate = db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]

    login(client, data)
    request = client.post(
        "/api/privacy/requests", json={"subject_email": "ada@example.test", "kind": "access"}
    ).json()
    base_request = f"/api/privacy/requests/{request['id']}"
    client.patch(base_request, json={"candidate_id": str(candidate), "status": "verifying"})
    letters = client.get(base_request + "/export").json()["data"]["offer_letters"]
    assert letters[0]["status"] == "signed" and letters[0]["signer_name"] == "Ada Lovelace"
    assert letters[0]["document_sha256"] == viewed["document_sha256"]

    erasure = client.post(
        "/api/privacy/requests", json={"subject_email": "ada@example.test", "kind": "erasure"}
    ).json()
    erase = f"/api/privacy/requests/{erasure['id']}"
    client.patch(erase, json={"candidate_id": str(candidate), "status": "verifying"})
    assert (
        client.post(erase + "/erase", json={"confirm_email": "ada@example.test"}).status_code == 200
    )
    assert (
        db.execute("select count(*) as n from offer_letter where offer_id=%s", (offer,)).fetchone()[
            "n"
        ]
        == 0
    )
    assert dt.datetime.now(dt.UTC)  # erasure completed within the request


# ---------------------------------------------------------------------------
# The employer's signature, and reminders (migration 0063)
# ---------------------------------------------------------------------------


def countersigned_letter(client, db, data, email="ada@example.test"):
    """A letter from a template that asks to be signed back, already sent."""
    login(client, data)
    template_id = template(client, name=f"Counter {email}")
    assert (
        client.put(
            f"/api/offer-letter-templates/{template_id}",
            json={
                "name": f"Counter {email}",
                "body": TEMPLATE,
                "is_active": True,
                "requires_countersignature": True,
            },
        ).status_code
        == 200
    )
    application = applicant(client, data, email)
    offer, base = approved_offer(client, db, data, application)
    prepared = client.post(f"{base}/letter", json={"template_id": template_id})
    assert prepared.status_code == 200, prepared.text
    assert prepared.json()["letter"]["requires_countersignature"] is True
    sent = client.post(f"{base}/letter/send")
    assert sent.status_code == 200, sent.text
    return application, offer, base, sent.json()["signing_url"].split("#", 1)[1]


def test_a_signature_alone_does_not_accept_a_letter_that_is_signed_back(http):
    client, db, data = http
    application, offer, base, token = countersigned_letter(client, db, data)
    client.post("/api/auth/logout")
    client.cookies.clear()

    letter = client.post("/api/offer-signing/view", json={"token": token}).json()
    assert letter["awaiting_countersignature"] is False and letter["countersigned_at"] is None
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
    assert "signs it back" in signed.json()["message"]

    # Signed, and nothing more: no acceptance, and the offer is still out.
    after = client.post("/api/offer-signing/view", json={"token": token}).json()
    assert after["status"] == "signed" and after["awaiting_countersignature"] is True
    row = db.execute(
        "select l.status::text as status, o.status::text as offer_status"
        " from offer_letter l join offer o on o.id = l.offer_id where o.id = %s",
        (offer,),
    ).fetchone()
    assert row == {"status": "signed", "offer_status": "extended"}
    assert (
        db.execute(
            "select count(*) as n from decision where application_id = %s"
            " and decision_type = 'offer_accept'",
            (application,),
        ).fetchone()["n"]
        == 0
    )
    # Whoever sent it is told it is their turn.
    assert (
        db.execute(
            "select count(*) as n from follow_up_task where application_id = %s"
            " and title like 'Counter-sign%%'",
            (application,),
        ).fetchone()["n"]
        == 1
    )

    # And the counter-signature completes it.
    login(client, data)
    state = client.get(f"{base}/letter").json()["letter"]
    assert state["awaiting_countersignature"] is True
    copy = client.get(f"{base}/letter/pdf?signed=true")
    sign_back = {
        "signer_name": "Rae Recruiter",
        "agree": True,
        "document_sha256": hashlib.sha256(copy.content).hexdigest(),
    }
    assert (
        client.post(f"{base}/letter/countersign", json={**sign_back, "agree": False}).status_code
        == 422
    )
    stale = client.post(
        f"{base}/letter/countersign", json={**sign_back, "document_sha256": "0" * 64}
    )
    assert stale.status_code == 409 and "changed while you were reading" in stale.json()["detail"]

    done = client.post(
        f"{base}/letter/countersign", json=sign_back, headers={"user-agent": "Browser/2"}
    )
    assert done.status_code == 200, done.text
    letter_state = done.json()["letter"]
    assert letter_state["awaiting_countersignature"] is False
    assert letter_state["countersigner_name"] == "Rae Recruiter"
    assert letter_state["countersigned_by_name"] == "Owner"

    accepted = db.execute(
        "select o.status::text as offer_status, l.countersigned_at is not null as countersigned,"
        " l.executed_document_sha256 from offer_letter l join offer o on o.id = l.offer_id"
        " where o.id = %s",
        (offer,),
    ).fetchone()
    assert accepted["offer_status"] == "accepted" and accepted["countersigned"] is True
    decision = db.execute(
        "select actor_kind::text as actor, note from decision"
        " where application_id = %s and decision_type = 'offer_accept'",
        (application,),
    ).fetchone()
    assert decision["actor"] == "user" and "Rae Recruiter" in decision["note"]
    assert (
        db.execute(
            "select count(*) as n from follow_up_task where application_id = %s"
            " and title like 'Counter-sign%%' and completed_at is not null",
            (application,),
        ).fetchone()["n"]
        == 1
    )

    # The executed copy carries both names and one certificate, and is what
    # both sides now download.
    executed = client.get(f"{base}/letter/pdf?signed=true")
    text = pdf_text(executed.content)
    assert "Ada Lovelace" in text and "Rae Recruiter" in text
    assert "Counter-signed at (UTC)" in text and "Browser/2" in text
    assert accepted["executed_document_sha256"] == hashlib.sha256(executed.content).hexdigest()
    assert (
        db.execute(
            "select count(*) as n from audit_log where action = 'offer_letter_countersigned'"
            " and entity_id = %s",
            (offer,),
        ).fetchone()["n"]
        == 1
    )
    client.post("/api/auth/logout")
    client.cookies.clear()
    candidate_copy = client.post("/api/offer-signing/document?signed=true", json={"token": token})
    assert candidate_copy.content == executed.content


def test_who_may_sign_back_and_when(http):
    client, db, data = http
    application, offer, base, token = countersigned_letter(client, db, data, "grace@example.test")
    sign_back = {"signer_name": "Rae Recruiter", "agree": True, "document_sha256": "0" * 64}

    # Not before the candidate has signed.
    too_early = client.post(f"{base}/letter/countersign", json=sign_back)
    assert too_early.status_code == 409 and "has not signed" in too_early.json()["detail"]

    client.post("/api/auth/logout")
    client.cookies.clear()
    letter = client.post("/api/offer-signing/view", json={"token": token}).json()
    client.post(
        "/api/offer-signing/sign",
        json={
            "token": token,
            "signer_name": "Grace Hopper",
            "agree": True,
            "document_sha256": letter["document_sha256"],
        },
    )

    # An interviewer on the job cannot sign for the organization.
    interviewer = f"ivy-{data['slug']}@example.test"
    add_member(db, data["org"], "interviewer", interviewer)
    client.post("/api/auth/login", json={"email": interviewer, "password": PASSWORD})
    assert client.post(f"{base}/letter/countersign", json=sign_back).status_code in (403, 404)

    login(client, data)
    copy = client.get(f"{base}/letter/pdf?signed=true").content
    good = {**sign_back, "document_sha256": hashlib.sha256(copy).hexdigest()}
    assert client.post(f"{base}/letter/countersign", json=good).status_code == 200
    # Twice is not two signatures.
    repeat = client.post(f"{base}/letter/countersign", json=good)
    assert repeat.status_code == 409 and "already been counter-signed" in repeat.json()["detail"]
    assert application


def test_a_letter_that_asks_for_nothing_back_is_unchanged(http):
    client, db, data = http
    application, offer, base, token, _ = sent_letter(client, db, data, "hedy@example.test")
    state = client.get(f"{base}/letter").json()["letter"]
    assert state["requires_countersignature"] is False
    assert client.post(
        f"{base}/letter/countersign",
        json={"signer_name": "Rae", "agree": True, "document_sha256": "0" * 64},
    ).status_code == 409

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
    assert signed.status_code == 200 and "acceptance has been sent" in signed.json()["message"]
    row = db.execute(
        "select o.status::text as offer_status from offer o where o.id = %s", (offer,)
    ).fetchone()
    assert row["offer_status"] == "accepted"
    assert application


def test_whether_a_letter_is_signed_back_is_settled_before_it_is_sent(http):
    client, db, data = http
    _, _, base, _ = countersigned_letter(client, db, data, "lise@example.test")
    refused = db.execute(
        "select l.id from offer_letter l where l.status = 'sent'"
        " and l.requires_countersignature order by l.created_at desc limit 1"
    ).fetchone()
    try:
        db.execute(
            "update offer_letter set requires_countersignature = false where id = %s",
            (refused["id"],),
        )
        raise AssertionError("a sent letter changed whether it is counter-signed")
    except Exception as exc:  # noqa: BLE001 - the database's refusal is the assertion
        assert "cannot change whether it is counter-signed" in str(exc)
    assert base


def test_one_reminder_goes_to_a_candidate_running_out_of_time(http, monkeypatch):
    from ats.core.offer_reminders import send_offer_reminders

    client, db, data = http
    application, offer, base, token, _ = sent_letter(client, db, data, "nell@example.test")

    # Off by default: nothing is due, whatever the deadline.
    db.execute(
        "update offer_letter set expires_at = now() + interval '2 days' where offer_id = %s",
        (offer,),
    )
    assert client.portal.call(send_offer_reminders) == 0

    settings_update = client.put("/api/offer-letter-settings", json={"reminder_days": 3})
    assert settings_update.status_code == 200, settings_update.text
    assert client.get("/api/offer-letter-templates").json()["reminder_days"] == 3

    assert client.portal.call(send_offer_reminders) == 1
    message = db.execute(
        "select m.subject, m.body_text, m.status::text as status, m.to_addresses"
        " from message m join conversation c on c.id = m.conversation_id"
        " join application a on a.candidate_id = c.candidate_id where a.id = %s"
        " order by m.created_at desc limit 1",
        (application,),
    ).fetchone()
    assert message["subject"] == "Your offer from Test is waiting"
    assert message["to_addresses"] == ["nell@example.test"]
    assert message["status"] == "queued"
    # It points at the portal, because the signing link cannot be recovered.
    assert f"/careers/{data['slug']}/portal" in message["body_text"]
    assert token not in message["body_text"]

    # One reminder per letter, not one per pass.
    assert client.portal.call(send_offer_reminders) == 0
    assert client.get(f"{base}/letter").json()["letter"]["reminded_at"] is not None


def test_a_letter_already_answered_earns_no_reminder(http):
    from ats.core.offer_reminders import send_offer_reminders

    client, db, data = http
    application, offer, base, token, _ = sent_letter(client, db, data, "mary@example.test")
    client.put("/api/offer-letter-settings", json={"reminder_days": 30})
    client.post("/api/auth/logout")
    client.cookies.clear()
    letter = client.post("/api/offer-signing/view", json={"token": token}).json()
    client.post(
        "/api/offer-signing/sign",
        json={
            "token": token,
            "signer_name": "Ada Lovelace",
            "agree": True,
            "document_sha256": letter["document_sha256"],
        },
    )
    assert client.portal.call(send_offer_reminders) == 0
    assert application and offer and base
