"""SMS and WhatsApp to and from candidates (migration 0121)."""

from __future__ import annotations

import json
import urllib.parse

import httpx
import pytest
from test_http import apply, login
from test_http import http as http

from ats.core import text_messages as texts
from ats.core.email_config import site_address

SID = "AC" + "a" * 32
CONTENT = "HX" + "b" * 32
REAL_CLIENT = httpx.AsyncClient


class Providers:
    """Twilio's and Meta's APIs, as far as openATS uses them."""

    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.refuse = False

    def handle(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.startswith(f"{texts.TWILIO_API}/Accounts/{SID}.json"):
            return httpx.Response(200, json={"sid": SID})
        if url.endswith("/Messages.json"):
            form = dict(urllib.parse.parse_qsl(request.content.decode()))
            if self.refuse:
                return httpx.Response(
                    400,
                    json={"code": 21610, "message": "Attempt to send to unsubscribed recipient"},
                )
            self.sent.append({"provider": "twilio", **form})
            return httpx.Response(201, json={"sid": f"SM{len(self.sent)}"})
        if url.startswith(f"{texts.META_API}/123456789") and request.method == "GET":
            return httpx.Response(200, json={"display_phone_number": "+91 98765 00000"})
        if url == f"{texts.META_API}/123456789/messages":
            self.sent.append({"provider": "meta", **json.loads(request.content)})
            return httpx.Response(200, json={"messages": [{"id": "wamid.1"}]})
        return httpx.Response(404)


@pytest.fixture
def texting(http, monkeypatch):
    client, db, data = http
    login(client, data)
    fake = Providers()

    def make(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(fake.handle)
        return REAL_CLIENT(*args, **kwargs)

    monkeypatch.setattr(texts.httpx, "AsyncClient", make)
    return client, db, data, fake


def twilio(client, **extra):
    return client.put(
        "/api/integrations/text-messages",
        json={
            "provider": "twilio",
            "sms_enabled": True,
            "whatsapp_enabled": True,
            "twilio_account_sid": SID,
            "twilio_auth_token": "tok-secret",
            "twilio_sms_from": "+15005550006",
            "twilio_whatsapp_from": "+14155238886",
            **extra,
        },
    )


def candidate_with_phone(client, db, data, phone="98765 43210"):
    application = apply(client, data)
    candidate = db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]
    db.execute(
        "insert into candidate_phone (org_id, candidate_id, phone, is_primary)"
        " values (%s,%s,%s,true)"
        " on conflict do nothing",
        (data["org"], candidate, phone),
    )
    login(client, data)
    return str(candidate), application


def test_normalising_numbers():
    for raw in ("+91 98765 43210", "0091 98765 43210", "098765 43210", "98765-43210"):
        assert texts.normalise_phone(raw, "+91") == "+919876543210"
    assert texts.normalise_phone("12", "+91") is None


def test_twilio_is_checked_and_its_token_never_comes_back(texting):
    client, db, data, _ = texting
    saved = twilio(client)
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["provider"] == "twilio" and body["has_secret"] and "tok-secret" not in saved.text
    assert body["inbound_url"].endswith(
        "/api/text/twilio/"
        + db.execute(
            "select inbound_key from text_message_setting where org_id=%s", (data["org"],)
        ).fetchone()["inbound_key"]
    )
    meta_sms = client.put(
        "/api/integrations/text-messages", json={"provider": "meta", "sms_enabled": True}
    )
    assert meta_sms.status_code == 422


def test_nobody_is_texted_without_saying_yes_and_texts_are_sent_by_the_worker(texting):
    client, db, data, fake = texting
    assert twilio(client).status_code == 200
    candidate, application = candidate_with_phone(client, db, data)
    page = client.get(f"/api/candidates/{candidate}/texts").json()
    assert page["phone"] == "+919876543210" and page["consent"] is None
    refused = client.post(
        f"/api/candidates/{candidate}/texts", json={"channel": "sms", "body": "Hi"}
    )
    assert refused.status_code == 409 and "agreed" in refused.json()["detail"]

    agreed = client.post(
        f"/api/candidates/{candidate}/texts/consent",
        json={"granted": True, "how": "Asked on our phone call, 8 Nov"},
    )
    assert agreed.json()["consent"]["granted"] is True
    sent = client.post(
        f"/api/candidates/{candidate}/texts",
        json={"channel": "sms", "body": "Are you free on Tuesday?", "application_id": application},
    )
    assert sent.status_code == 201 and sent.json()["messages"][-1]["status"] == "queued"
    assert client.portal.call(texts.deliver_text_messages) == 1
    [sms] = fake.sent
    assert (sms["To"], sms["From"], sms["Body"]) == (
        "+919876543210",
        "+15005550006",
        "Are you free on Tuesday?",
    )
    assert (
        client.get(f"/api/candidates/{candidate}/texts").json()["messages"][-1]["status"] == "sent"
    )


def test_whatsapp_needs_a_template_until_the_candidate_writes(texting):
    client, db, data, fake = texting
    assert twilio(client).status_code == 200
    candidate, _ = candidate_with_phone(client, db, data)
    client.post(
        f"/api/candidates/{candidate}/texts/consent", json={"granted": True, "how": "Phone call"}
    )
    client.post(f"/api/candidates/{candidate}/texts", json={"channel": "whatsapp", "body": "Hello"})
    client.portal.call(texts.deliver_text_messages)
    [failed] = client.get(f"/api/candidates/{candidate}/texts").json()["messages"]
    assert failed["status"] == "failed" and "approved template" in failed["error"] and not fake.sent

    assert twilio(client, twilio_content_sid=CONTENT).status_code == 200
    client.post(
        f"/api/candidates/{candidate}/texts", json={"channel": "whatsapp", "body": "Hello again"}
    )
    client.portal.call(texts.deliver_text_messages)
    assert fake.sent[-1]["ContentSid"] == CONTENT
    assert json.loads(fake.sent[-1]["ContentVariables"]) == {"1": "Hello again"}
    assert fake.sent[-1]["To"] == "whatsapp:+919876543210"

    # Once they write, the window is open and plain text goes.
    db.execute(
        "select text_inbound(%s, 'whatsapp', '+919876543210', 'Yes please', 'SMx')", (data["org"],)
    )
    client.post(f"/api/candidates/{candidate}/texts", json={"channel": "whatsapp", "body": "Great"})
    client.portal.call(texts.deliver_text_messages)
    assert fake.sent[-1]["Body"] == "Great" and "ContentSid" not in fake.sent[-1]


def test_twilio_replies_are_signed_land_on_the_record_and_stop_withdraws_consent(texting):
    client, db, data, _ = texting
    assert twilio(client).status_code == 200
    candidate, _ = candidate_with_phone(client, db, data)
    client.post(
        f"/api/candidates/{candidate}/texts/consent", json={"granted": True, "how": "Phone call"}
    )
    key = db.execute(
        "select inbound_key from text_message_setting where org_id=%s", (data["org"],)
    ).fetchone()["inbound_key"]
    path = f"/api/text/twilio/{key}"
    url = f"{site_address() or 'https://testserver'}{path}"

    def post(form, signature=None):
        client.cookies.clear()
        sig = signature or texts.twilio_signature("tok-secret", url, form)
        return client.post(path, data=form, headers={"X-Twilio-Signature": sig})

    reply = {"From": "+919876543210", "Body": "Tuesday works", "MessageSid": "SM100"}
    assert post(reply, signature="forged").status_code == 403
    assert post(reply).status_code == 200
    assert post(reply).status_code == 200  # Twilio retried: stored once
    login(client, data)
    page = client.get(f"/api/candidates/{candidate}/texts").json()
    assert [m["body"] for m in page["messages"] if m["direction"] == "in"] == ["Tuesday works"]
    assert (
        db.execute(
            "select count(*) as n from follow_up_task where title like '%%replied by text'"
        ).fetchone()["n"]
        == 1
    )

    assert post({"From": "+919876543210", "Body": "STOP", "MessageSid": "SM101"}).status_code == 200
    login(client, data)
    assert client.get(f"/api/candidates/{candidate}/texts").json()["consent"]["granted"] is False
    assert (
        client.post(
            f"/api/candidates/{candidate}/texts", json={"channel": "sms", "body": "Hi"}
        ).status_code
        == 409
    )


def test_meta_verifies_signs_and_sends_whatsapp(texting):
    client, db, data, fake = texting
    saved = client.put(
        "/api/integrations/text-messages",
        json={
            "provider": "meta",
            "whatsapp_enabled": True,
            "meta_phone_number_id": "123456789",
            "meta_access_token": "EAAG-token",
            "meta_app_secret": "app-secret",
            "meta_template_name": "hiring_update",
            "meta_template_language": "en",
        },
    )
    assert saved.status_code == 200, saved.text
    setup = saved.json()
    assert setup["meta_verify_token"] and "EAAG-token" not in saved.text
    path = urllib.parse.urlsplit(setup["inbound_url"]).path
    client.cookies.clear()
    check = client.get(
        path,
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": setup["meta_verify_token"],
            "hub.challenge": "42",
        },
    )
    assert check.text == "42"
    assert (
        client.get(
            path, params={"hub.mode": "subscribe", "hub.verify_token": "no", "hub.challenge": "42"}
        ).status_code
        == 403
    )

    login(client, data)
    candidate, _ = candidate_with_phone(client, db, data)
    client.post(
        f"/api/candidates/{candidate}/texts/consent", json={"granted": True, "how": "Phone call"}
    )
    client.post(
        f"/api/candidates/{candidate}/texts",
        json={"channel": "whatsapp", "body": "Interview confirmed"},
    )
    client.portal.call(texts.deliver_text_messages)
    sent = fake.sent[-1]
    assert sent["to"] == "919876543210" and sent["template"]["name"] == "hiring_update"
    assert sent["template"]["components"][0]["parameters"][0]["text"] == "Interview confirmed"

    body = json.dumps(
        {
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "messages": [
                                    {
                                        "from": "919876543210",
                                        "id": "wamid.in1",
                                        "type": "text",
                                        "text": {"body": "Thanks!"},
                                    }
                                ]
                            }
                        }
                    ]
                }
            ]
        }
    ).encode()
    client.cookies.clear()
    bad = client.post(path, content=body, headers={"X-Hub-Signature-256": "sha256=0"})
    assert bad.status_code == 403
    good = client.post(
        path,
        content=body,
        headers={
            "X-Hub-Signature-256": texts.meta_signature("app-secret", body),
            "Content-Type": "application/json",
        },
    )
    assert good.status_code == 200
    login(client, data)
    assert (
        client.get(f"/api/candidates/{candidate}/texts").json()["messages"][-1]["body"] == "Thanks!"
    )


def test_the_careers_form_records_the_tick_only_when_texting_is_on(texting):
    client, db, data, _ = texting
    detail = client.get(f"/api/careers/{data['slug']}/jobs/{data['job']}").json()
    assert detail["texts"] is False
    assert twilio(client).status_code == 200
    client.cookies.clear()
    assert client.get(f"/api/careers/{data['slug']}/jobs/{data['job']}").json()["texts"] is True
    applied = client.post(
        f"/api/careers/{data['slug']}/jobs/{data['job']}/apply",
        json={
            "first_name": "Grace",
            "last_name": "Hopper",
            "email": "grace@example.test",
            "phone": "+91 99999 11111",
            "consent_to_processing": True,
            "text_consent": True,
        },
    )
    assert applied.status_code == 200, applied.text
    row = db.execute(
        "select granted, captured_via from consent_record where purpose='text_messages'"
        " and org_id=%s",
        (data["org"],),
    ).fetchone()
    assert row["granted"] is True and row["captured_via"] == "careers form"
