"""The offer and its letter: which moves are allowed, and that the two agree (0141).

Nine places move one of these two statuses, and only the candidate's signing
path ever checked the rules. These tests hold the rules themselves, so a tenth
place cannot quietly invent a new one.
"""

from __future__ import annotations

import psycopg
import pytest
from test_http import http as http
from test_http import login
from test_offer_letters import applicant, sent_letter, template

SIGNED = (
    "status='signed', signed_at=now(), signer_name='Ada', signer_ip='127.0.0.1',"
    " signed_document_key='k', signed_document_sha256=repeat('a', 64)"
)


def offer_waiting_for_approval(client, db, data, email):
    """A fresh offer submitted for approval: its own state, reached its own way."""
    login(client, data)
    template(client, name=f"Standard {email}")
    application = applicant(client, data, email)
    created = client.post(
        f"/api/applications/{application}/offers",
        json={"base_salary": "85000", "currency": "GBP", "pay_interval": "year",
              "start_date": "2026-10-01"},
    ).json()
    base = f"/api/applications/{application}/offers/{created['id']}"
    acted = client.post(f"{base}/actions", json={"expected_status": "draft", "action": "submit"})
    assert acted.status_code == 200, acted.text
    return created["id"]


def offer_status(db, offer):
    return db.execute("select status::text as s from offer where id=%s", (offer,)).fetchone()["s"]


def letter_of(db, offer):
    return db.execute(
        "select id, status::text as s from offer_letter where offer_id=%s", (offer,)
    ).fetchone()


@pytest.mark.parametrize(
    ("frm", "to"),
    [
        ("extended", "pending_approval"),
        ("accepted", "extended"),
        ("accepted", "declined"),
        ("declined", "accepted"),
    ],
)
def test_an_offer_cannot_make_a_move_the_product_never_makes(http, frm, to):
    client, db, data = http
    _, offer, _, _, _ = sent_letter(client, db, data, f"ada.{frm}.{to}@example.test")
    # The letter is out, so void it first: this is about the offer's own rule.
    db.execute("update offer_letter set status='void', voided_at=now() where offer_id=%s", (offer,))
    if frm != "extended":
        # Reached the way the product reaches it, from extended.
        db.execute("update offer set status=%s, decided_at=now() where id=%s", (frm, offer))
    with pytest.raises(psycopg.errors.RestrictViolation, match="offer cannot go from"):
        db.execute("update offer set status=%s where id=%s", (to, offer))
    assert offer_status(db, offer) == frm


@pytest.mark.parametrize("to", ["extended", "accepted"])
def test_an_offer_waiting_for_approval_cannot_skip_it(http, to):
    client, db, data = http
    offer = offer_waiting_for_approval(client, db, data, f"ada.waiting.{to}@example.test")
    assert offer_status(db, offer) == "pending_approval"
    with pytest.raises(psycopg.errors.RestrictViolation, match="offer cannot go from"):
        db.execute("update offer set status=%s where id=%s", (to, offer))
    assert offer_status(db, offer) == "pending_approval"


@pytest.mark.parametrize(
    ("frm", "to"), [("signed", "sent"), ("void", "sent"), ("declined", "signed")]
)
def test_an_answered_letter_is_never_rewritten(http, frm, to):
    client, db, data = http
    _, offer, _, _, _ = sent_letter(client, db, data, f"ada.l.{frm}.{to}@example.test")
    letter = letter_of(db, offer)
    if frm == "signed":
        db.execute("update offer set status='accepted', decided_at=now() where id=%s", (offer,))
        db.execute(f"update offer_letter set {SIGNED} where id=%s", (letter["id"],))
    elif frm == "declined":
        db.execute("update offer set status='declined', decided_at=now() where id=%s", (offer,))
        db.execute(
            "update offer_letter set status='declined', declined_at=now() where id=%s",
            (letter["id"],),
        )
    else:
        db.execute(
            "update offer_letter set status='void', voided_at=now() where id=%s", (letter["id"],)
        )
    with pytest.raises(psycopg.errors.RestrictViolation, match="letter cannot go from"):
        db.execute("update offer_letter set status=%s where id=%s", (to, letter["id"]))


def test_a_letter_and_its_offer_must_still_agree_when_the_transaction_commits(http):
    client, db, data = http
    _, offer, _, _, _ = sent_letter(client, db, data, "ada.agree@example.test")
    letter = letter_of(db, offer)

    # Signing the letter without accepting the offer: allowed to happen, and
    # refused at commit, which is where the two are compared.
    refused = "signed letter needs an accepted offer"
    with pytest.raises(psycopg.errors.RestrictViolation, match=refused):
        with db.transaction():
            db.execute(f"update offer_letter set {SIGNED} where id=%s", (letter["id"],))
    assert letter_of(db, offer)["s"] == "sent" and offer_status(db, offer) == "extended"

    # Both together, in either order, is fine.
    with db.transaction():
        db.execute(f"update offer_letter set {SIGNED} where id=%s", (letter["id"],))
        db.execute("update offer set status='accepted', decided_at=now() where id=%s", (offer,))
    assert letter_of(db, offer)["s"] == "signed" and offer_status(db, offer) == "accepted"


def test_withdrawing_an_offer_voids_its_letter_rather_than_leaving_it_signable(http):
    client, db, data = http
    application, offer, base, _, _ = sent_letter(client, db, data, "ada.rescind@example.test")
    rescinded = client.post(
        f"{base}/actions",
        json={
            "expected_status": "extended",
            "action": "rescind",
            "note": "The role was put on hold.",
        },
    )
    assert rescinded.status_code == 200, rescinded.text
    assert offer_status(db, offer) == "rescinded"
    # A void letter says nothing about its offer, which is why this is allowed.
    assert letter_of(db, offer)["s"] == "void"
