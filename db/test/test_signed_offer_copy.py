"""The candidate gets their signed offer letter by email (0152).

Signing used to offer the copy on the page and nowhere else, and a letter the
employer signs back promised "you will hear from them" without anyone writing.
"""

from __future__ import annotations

import hashlib

from test_http import http as http
from test_http import login, server_mail
from test_offer_letters import countersigned_letter, pdf_text, sent_letter

from ats.core.mail_delivery import deliver_system_emails


def sign_as_candidate(client, token):
    client.post("/api/auth/logout")
    client.cookies.clear()
    letter = client.post("/api/offer-signing/view", json={"token": token}).json()
    signed = client.post("/api/offer-signing/sign", json={
        "token": token, "signer_name": "Ada Lovelace", "agree": True,
        "document_sha256": letter["document_sha256"],
    })
    assert signed.status_code == 200, signed.text
    return signed.json()["message"]


def copies(db, org):
    return db.execute(
        "select purpose, to_address::text, subject, body_text, attachment_name, attachment_key"
        " from system_email where org_id = %s and purpose like 'offer_letter_%%'"
        " order by created_at",
        (org,),
    ).fetchall()


def test_signing_emails_the_candidate_their_signed_copy_attached(http, monkeypatch):
    client, db, data = http
    _, _, _, token, _ = sent_letter(client, db, data)
    message = sign_as_candidate(client, token)
    assert "on its way to you by email" in message

    [copy] = copies(db, data["org"])
    assert copy["purpose"] == "offer_letter_signed"
    assert copy["to_address"] == "ada@example.test"
    assert copy["subject"] == "Your signed offer for Engineer at Test"
    assert copy["body_text"].startswith("Hello Ada,")
    assert "will be in touch about what happens next" in copy["body_text"]
    assert copy["attachment_name"] == "offer-letter-signed.pdf"
    signed_key = db.execute(
        "select signed_document_key from offer_letter where org_id = %s", (data["org"],)
    ).fetchone()["signed_document_key"]
    assert copy["attachment_key"] == signed_key

    sent = []

    class Recorder:
        async def send(self, *, to, subject, body_text, from_address, message_id=None,
                       calendar=None, attachment=None):
            sent.append((to, subject, attachment))
            return "<provider-id>"

    server_mail(monkeypatch, Recorder())
    assert client.portal.call(deliver_system_emails) >= 1
    [(to, subject, attachment)] = [s for s in sent if s[1].startswith("Your signed offer")]
    assert to == ["ada@example.test"]
    assert attachment.filename == "offer-letter-signed.pdf"
    assert attachment.content_type == "application/pdf"
    assert "Ada Lovelace" in pdf_text(attachment.data)
    # The outbox kept the key, not the file, and the body is cleared once sent.
    row = db.execute(
        "select status, body_text from system_email where purpose = 'offer_letter_signed'"
        " and org_id = %s",
        (data["org"],),
    ).fetchone()
    assert row == {"status": "sent", "body_text": None}


def test_a_letter_signed_back_sends_the_completed_copy_too(http):
    client, db, data = http
    _, _, base, token = countersigned_letter(client, db, data)
    message = sign_as_candidate(client, token)
    assert "completed copy by email" in message
    [first] = copies(db, data["org"])
    assert "signs it back to complete it" in first["body_text"]

    login(client, data)
    copy = client.get(f"{base}/letter/pdf?signed=true")
    done = client.post(f"{base}/letter/countersign", json={
        "signer_name": "Rae Recruiter", "agree": True,
        "document_sha256": hashlib.sha256(copy.content).hexdigest(),
    })
    assert done.status_code == 200, done.text

    first, completed = copies(db, data["org"])
    assert completed["purpose"] == "offer_letter_completed"
    assert completed["subject"] == "Your completed offer for Engineer at Test"
    assert completed["attachment_name"] == "offer-letter-completed.pdf"
    executed = db.execute(
        "select executed_document_key from offer_letter where org_id = %s", (data["org"],)
    ).fetchone()["executed_document_key"]
    assert completed["attachment_key"] == executed != first["attachment_key"]
