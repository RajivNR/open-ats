"""Offer letters signed through DocuSeal (migration 0123)."""

from __future__ import annotations

import base64

import httpx
import pytest
from test_http import http as http
from test_offer_letters import sent_letter

from ats.config import settings
from ats.core import docuseal

REAL_CLIENT = httpx.AsyncClient
SIGNED_PDF = b"%PDF-1.7\n% signed by DocuSeal\n%%EOF"


class FakeDocuseal:
    def __init__(self) -> None:
        self.created: list[dict] = []
        self.status = "pending"
        self.declined = False
        self.key_ok = True

    def handle(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.startswith("https://files.docuseal.test/"):
            return httpx.Response(200, content=SIGNED_PDF)
        if request.headers.get("x-auth-token") != "ds-key" or not self.key_ok:
            return httpx.Response(401, json={"error": "Not authenticated"})
        if url.startswith("https://api.docuseal.com/templates"):
            return httpx.Response(200, json={"data": []})
        if url == "https://api.docuseal.com/submissions/pdf" and request.method == "POST":
            import json

            body = json.loads(request.content)
            self.created.append(body)
            return httpx.Response(
                200,
                json={
                    "id": 77,
                    "status": "pending",
                    "submitters": [
                        {
                            "id": 1,
                            "slug": "abc123",
                            "email": body["submitters"][0]["email"],
                            "role": "Candidate",
                            "embed_src": "https://docuseal.com/s/abc123",
                        }
                    ],
                },
            )
        if url == "https://api.docuseal.com/submissions/77":
            submitter = {
                "status": "declined" if self.declined else "sent",
                "declined_at": "2026-11-08T10:00:00Z" if self.declined else None,
                "completed_at": "2026-11-08T10:00:00Z" if self.status == "completed" else None,
            }
            return httpx.Response(
                200, json={"id": 77, "status": self.status, "submitters": [submitter]}
            )
        if url.startswith("https://api.docuseal.com/submissions/77/documents"):
            return httpx.Response(
                200,
                json={
                    "id": 77,
                    "documents": [
                        {"name": "Offer letter", "url": "https://files.docuseal.test/signed.pdf"}
                    ],
                },
            )
        return httpx.Response(404)


@pytest.fixture
def ds(http, monkeypatch):
    client, db, data = http
    # The fake answers for names that do not resolve; the address guard has its
    # own tests in test_outbound_guard.py.
    monkeypatch.setenv("INTEGRATIONS_ALLOW_PRIVATE_ADDRESSES", "true")
    settings.cache_clear()
    fake = FakeDocuseal()

    def make(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(fake.handle)
        return REAL_CLIENT(*args, **kwargs)

    monkeypatch.setattr(docuseal.httpx, "AsyncClient", make)
    return client, db, data, fake


def set_up(client, key="ds-key"):
    return client.put("/api/integrations/esign", json={"api_key": key})


def anonymous(client):
    client.post("/api/auth/logout")
    client.cookies.clear()


def test_the_key_is_checked_and_kept_sealed(ds):
    client, db, data, fake = ds
    _, _, _, _, _ = sent_letter(client, db, data)
    fake.key_ok = False
    assert set_up(client).status_code == 422
    fake.key_ok = True
    saved = set_up(client)
    assert saved.status_code == 200 and saved.json()["provider"] == "docuseal"
    assert "ds-key" not in saved.text
    sealed = db.execute(
        "select api_key_sealed from esign_setting where org_id=%s", (data["org"],)
    ).fetchone()
    assert "ds-key" not in sealed["api_key_sealed"]
    assert (
        client.put("/api/integrations/esign", json={"base_url": "http://insecure.test"}).status_code
        == 422
    )


def test_signing_in_docuseal_signs_the_letter_and_accepts_the_offer(ds):
    client, db, data, fake = ds
    application, offer, base, token, _ = sent_letter(client, db, data)
    assert set_up(client).status_code == 200
    anonymous(client)

    shown = client.post("/api/offer-signing/view", json={"token": token}).json()
    assert shown["esign"] is True
    started = client.post("/api/offer-signing/esign", json={"token": token})
    assert started.status_code == 200, started.text
    assert started.json()["url"] == "https://docuseal.com/s/abc123"
    [created] = fake.created
    assert created["send_email"] is False
    assert created["submitters"][0]["email"] == "ada@example.test"
    pdf = base64.b64decode(created["documents"][0]["file"])
    assert pdf.startswith(b"%PDF")
    # Asking again reuses the same signing page.
    assert (
        client.post("/api/offer-signing/esign", json={"token": token})
        .json()["url"]
        .endswith("abc123")
    )
    assert len(fake.created) == 1

    db.execute(
        "update offer_letter_esign set next_check_at = now() where org_id=%s", (data["org"],)
    )
    assert client.portal.call(docuseal.sync_offer_signatures) == 0  # still pending
    fake.status = "completed"
    db.execute(
        "update offer_letter_esign set next_check_at = now() where org_id=%s", (data["org"],)
    )
    assert client.portal.call(docuseal.sync_offer_signatures) == 1

    letter = db.execute(
        "select status, signer_user_agent from offer_letter where token_hash is not null"
        " and org_id=%s",
        (data["org"],),
    ).fetchone()
    assert letter["status"] == "signed" and letter["signer_user_agent"] == "DocuSeal submission 77"
    assert (
        db.execute("select status from offer where id=%s", (offer,)).fetchone()["status"]
        == "accepted"
    )
    signed = client.post(
        "/api/offer-signing/document", json={"token": token}, params={"signed": "true"}
    )
    assert signed.content == SIGNED_PDF


def test_a_decline_in_docuseal_asks_the_team_rather_than_guessing_a_reason(ds):
    client, db, data, fake = ds
    _, offer, _, token, _ = sent_letter(client, db, data)
    assert set_up(client).status_code == 200
    anonymous(client)
    client.post("/api/offer-signing/esign", json={"token": token})
    fake.declined = True
    db.execute(
        "update offer_letter_esign set next_check_at = now() where org_id=%s", (data["org"],)
    )
    client.portal.call(docuseal.sync_offer_signatures)
    assert (
        db.execute(
            "select status from offer_letter_esign where org_id=%s", (data["org"],)
        ).fetchone()["status"]
        == "declined"
    )
    assert (
        db.execute("select status from offer where id=%s", (offer,)).fetchone()["status"]
        == "extended"
    )
    assert (
        db.execute(
            "select count(*) as n from follow_up_task where title like '%%declined to sign%%'"
        ).fetchone()["n"]
        == 1
    )


def test_without_docuseal_the_letter_is_signed_in_ats(ds):
    client, db, data, _ = ds
    _, _, _, token, _ = sent_letter(client, db, data)
    anonymous(client)
    assert client.post("/api/offer-signing/view", json={"token": token}).json()["esign"] is False
    assert client.post("/api/offer-signing/esign", json={"token": token}).status_code == 404
