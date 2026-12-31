"""Slack, Teams, Discord and Telegram channels: setup, what is sent, and what never is."""

from __future__ import annotations

import json

import pytest
from test_http import PASSWORD, add_member, apply, login
from test_http import http as http
from test_integrations import Receiver

from ats.config import settings
from ats.core import chat_notices
from ats.core.chat_notices import deliver_chat_messages, message, seal_url

SLACK_URL = "https://hooks.slack.com/services/T000/B000/abcdefghijklmnop"


@pytest.fixture
def receiver(monkeypatch):
    monkeypatch.setenv("WEBHOOK_ALLOW_PRIVATE_ADDRESSES", "true")
    settings.cache_clear()
    server = Receiver()
    yield server
    server.close()
    settings.cache_clear()


def add(client, **fields):
    body = {"kind": "teams", "name": "#hiring", "events": ["application.created"], **fields}
    return client.post("/api/integrations/chat-channels", json=body)


def test_slack_takes_only_slack_addresses_and_the_address_is_kept_sealed(http, monkeypatch):
    client, db, data = http
    monkeypatch.setenv("WEBHOOK_ALLOW_PRIVATE_ADDRESSES", "true")
    settings.cache_clear()
    login(client, data)
    wrong = add(client, kind="slack", url="https://example.test/services/T0/B0/x")
    assert wrong.status_code == 422 and "hooks.slack.com" in wrong.json()["detail"]
    assert add(client, kind="slack").status_code == 422  # no address at all

    created = add(client, kind="slack", url=SLACK_URL)
    assert created.status_code == 201, created.text
    channel = created.json()
    assert "url" not in channel and channel["url_hint"] == "hooks.slack.com/…mnop"
    stored = db.execute(
        "select url_sealed from chat_channel where id=%s", (channel["id"],)
    ).fetchone()["url_sealed"]
    assert "hooks.slack.com" not in stored and "abcdefghijklmnop" not in stored

    # Editing without an address keeps the one saved.
    edited = client.put(
        f"/api/integrations/chat-channels/{channel['id']}",
        json={"kind": "slack", "name": "#offers", "events": ["offer.accepted"]},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["name"] == "#offers" and edited.json()["url_hint"] == channel["url_hint"]
    assert (
        db.execute("select url_sealed from chat_channel where id=%s", (channel["id"],)).fetchone()[
            "url_sealed"
        ]
        == stored
    )
    # Erasure is for connected systems, not a channel.
    refused = client.put(
        f"/api/integrations/chat-channels/{channel['id']}",
        json={"kind": "slack", "name": "#x", "events": ["candidate.erased"]},
    )
    assert refused.status_code == 422
    assert client.delete(f"/api/integrations/chat-channels/{channel['id']}").status_code == 204
    assert client.get("/api/integrations/chat-channels").json() == []


def test_only_administrators_manage_channels(http):
    client, db, data = http
    add_member(db, data["org"], "recruiter", "rec@chat.test")
    client.post("/api/auth/login", json={"email": "rec@chat.test", "password": PASSWORD})
    assert client.get("/api/integrations/chat-channels").status_code == 403
    assert add(client, url="https://example.test/hook").status_code == 403


def test_a_new_application_reaches_teams_without_the_candidates_name(http, receiver):
    client, db, data = http
    login(client, data)
    channel = add(client, url=receiver.url).json()
    apply(client, data)
    [queued] = db.execute(
        "select event_type, data from chat_delivery where channel_id=%s", (channel["id"],)
    ).fetchall()
    assert queued["event_type"] == "application.created"
    assert "Ada" not in json.dumps(queued["data"])

    assert client.portal.call(deliver_chat_messages) == 1
    headers, body = receiver.requests[-1]
    card = json.loads(body)
    assert card["type"] == "message"
    content = card["attachments"][0]["content"]
    assert content["type"] == "AdaptiveCard"
    text = content["body"][0]["text"]
    assert text == "New application for Engineer."
    # "Ada" alone would match "AdaptiveCard".
    assert b"Lovelace" not in body and b"Ada Lovelace" not in body
    assert content["actions"][0]["url"].endswith(f"/jobs/{data['job']}")
    [row] = client.get("/api/integrations/chat-channels").json()
    assert row["delivered"] == 1 and row["pending"] == 0


def test_names_appear_only_where_the_channel_shows_them_and_never_after_erasure(http, receiver):
    client, db, data = http
    login(client, data)
    add(client, url=receiver.url, include_names=True)
    apply(client, data)
    client.portal.call(deliver_chat_messages)
    card = json.loads(receiver.requests[-1][1])
    assert card["attachments"][0]["content"]["body"][0]["text"] == (
        "New application for Engineer from Ada Lovelace."
    )
    assert "/candidates/" in card["attachments"][0]["content"]["actions"][0]["url"]

    # A message still waiting when the person is erased goes without the name.
    db.execute(
        "insert into chat_delivery (org_id, channel_id, event_id, event_type, data)"
        " select org_id, id, uuid_generate_v7(), 'application.hired', jsonb_build_object("
        " 'job_id', %s::text, 'candidate_id', (select candidate_id::text from application"
        " where job_id=%s limit 1)) from chat_channel where org_id=%s",
        (data["job"], data["job"], data["org"]),
    )
    db.execute(
        "update candidate set redacted_at=now(), first_name=null, last_name=null"
        " where id=(select candidate_id from application where job_id=%s limit 1)",
        (data["job"],),
    )
    client.portal.call(deliver_chat_messages)
    text = json.loads(receiver.requests[-1][1])["attachments"][0]["content"]["body"][0]["text"]
    assert text == "Hired for Engineer: a candidate."


def test_slack_gets_its_own_format_and_a_failure_never_reveals_the_address(http, receiver):
    client, db, data = http
    login(client, data)
    # Straight into the table: the API takes only hooks.slack.com addresses.
    db.execute(
        "insert into chat_channel (org_id, kind, name, url_sealed, url_hint, events)"
        " values (%s, 'slack', '#hiring', %s, 'local', '{application.created}')",
        (data["org"], seal_url(receiver.url)),
    )
    db.execute("update job set title='R&D <Lead>' where id=%s", (data["job"],))
    apply(client, data)
    client.portal.call(deliver_chat_messages)
    body = json.loads(receiver.requests[-1][1])
    assert body["text"].startswith("New application for R&amp;D &lt;Lead&gt;.")
    assert "|Open in openATS>" in body["text"]

    receiver.status = 500
    [channel] = client.get("/api/integrations/chat-channels").json()
    assert client.post(f"/api/integrations/chat-channels/{channel['id']}/test").status_code == 200
    assert client.portal.call(deliver_chat_messages) == 0
    [row] = client.get("/api/integrations/chat-channels").json()
    assert row["pending"] == 1 and row["last_error"] == "The service answered 500."
    assert "127.0.0.1" not in json.dumps(row)


def test_the_words_for_each_event():
    moved = {"to_stage": {"name": "Interview"}}
    assert message("application.stage_changed", moved, "Designer", None)[0] == (
        "A candidate moved to Interview for Designer."
    )
    assert message("offer.accepted", {}, "Designer", "Grace Hopper")[0] == (
        "Grace Hopper accepted the offer for Designer."
    )
    assert message("test", {}, None, None)[0].startswith("openATS is connected to this channel.")


DISCORD_URL = "https://discord.com/api/webhooks/123456789012345678/abcdefghijklmnopqrstuvwxyz0123"
TELEGRAM_URL = (
    "https://api.telegram.org/bot123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsawQ/sendMessage"
    "?chat_id=-1001234567890"
)


def test_discord_and_telegram_take_only_their_own_addresses(http, monkeypatch):
    client, db, data = http
    login(client, data)

    async def reachable(url: str) -> None:
        return None

    monkeypatch.setattr(chat_notices, "check_destination", reachable)
    wrong = add(client, kind="discord", url="https://example.test/api/webhooks/1/x")
    assert wrong.status_code == 422 and "discord.com/api/webhooks" in wrong.json()["detail"]
    discord = add(client, kind="discord", url=DISCORD_URL)
    assert discord.status_code == 201, discord.text
    assert discord.json()["url_hint"] == "discord.com/…0123"

    no_chat = add(client, kind="telegram", url=TELEGRAM_URL.split("?")[0])
    assert no_chat.status_code == 422 and "chat ID" in no_chat.json()["detail"]
    bad_token = add(client, kind="telegram", url=TELEGRAM_URL.replace(":AAH", "-AAH"))
    assert bad_token.status_code == 422
    telegram = add(client, kind="telegram", url=TELEGRAM_URL)
    assert telegram.status_code == 201, telegram.text
    # The token is in the address's path: the hint names only the chat.
    assert telegram.json()["url_hint"] == "Telegram chat -1001234567890"
    stored = db.execute(
        "select url_sealed from chat_channel where id=%s", (telegram.json()["id"],)
    ).fetchone()["url_sealed"]
    assert "AAHdqTcv" not in stored


def test_discord_never_pings_and_telegram_gets_plain_text(http, receiver):
    client, db, data = http
    login(client, data)
    for kind, url in (("discord", receiver.url), ("telegram", receiver.url + "?chat_id=-100123")):
        db.execute(
            "insert into chat_channel (org_id, kind, name, url_sealed, url_hint, events,"
            " include_names) values (%s, %s, %s, %s, 'local', '{application.created}', true)",
            (data["org"], kind, f"#{kind}", seal_url(url)),
        )
    db.execute("update job set title='C_ and *nix @everyone' where id=%s", (data["job"],))
    apply(client, data)
    assert client.portal.call(deliver_chat_messages) == 2
    bodies = [json.loads(body) for _, body in receiver.requests[-2:]]
    [discord] = [b for b in bodies if "content" in b]
    [telegram] = [b for b in bodies if "chat_id" in b]
    assert discord["allowed_mentions"] == {"parse": []}
    assert discord["content"].startswith(r"New application for C\_ and \*nix @everyone from Ada")
    assert "\n<https://" in discord["content"]
    assert telegram["chat_id"] == "-100123" and "parse_mode" not in telegram
    assert telegram["text"].startswith("New application for C_ and *nix @everyone from Ada")
