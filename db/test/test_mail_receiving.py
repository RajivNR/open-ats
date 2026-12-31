"""Reply threading, duplicate delivery, access boundaries and IMAP checkpoints."""

from __future__ import annotations

import asyncio
from email.message import EmailMessage

from test_http import apply, login, server_mail
from test_http import http as http
from test_parsing import _SyncConn

from ats.config import Settings
from ats.core.mail_receiving import _fetch, ingest_reply, parse_reply
from ats.db import Principal, tenant_tx


def reply_bytes(
    sender="ada@example.test",
    reference="<outbound@example.test>",
    message_id="<reply@example.test>",
):
    message = EmailMessage()
    message["From"] = sender
    message["To"] = "recruiting@example.test"
    message["Subject"] = "Re: Interview"
    message["Message-ID"] = message_id
    message["In-Reply-To"] = reference
    message.set_content("Tuesday works for me.")
    return message.as_bytes()


def test_incoming_reply_threads_once_and_respects_candidate_access(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    candidate = db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]
    base = f"/api/candidates/{candidate}/messages"
    result = client.post(
        base,
        json={
            "to": ["ada@example.test"],
            "subject": "Interview",
            "body_text": "Can you meet on Tuesday?",
        },
    )
    assert result.status_code == 201
    db.execute(
        "update message set status='sent',delivery_started_at=now(),"
        "provider_message_id='<outbound@example.test>'"
        " where id=%s",
        (result.json()["id"],),
    )
    principal = Principal(data["org"], data["user"])

    def ingest(raw):
        with db.transaction():
            db.execute("set local role ats_app")
            db.execute(
                "select set_config('ats.org_id',%s,true),set_config('ats.user_id',%s,true)",
                (str(data["org"]), str(data["user"])),
            )
            return asyncio.run(ingest_reply(_SyncConn(db), principal, raw))

    assert ingest(reply_bytes()) == "received"
    assert ingest(reply_bytes()) == "duplicate"
    assert ingest(reply_bytes(sender="stranger@example.test")) == "unmatched"
    assert ingest(reply_bytes(reference="<unknown@example.test>")) == "unmatched"
    messages = client.get(base).json()
    assert len(messages) == 2 and messages[-1]["direction"] == "inbound"
    assert messages[-1]["status"] == "received"
    db.execute("update membership set role='interviewer' where user_id=%s", (data["user"],))
    assert ingest(reply_bytes(message_id="<second@example.test>")) == "unmatched"


def test_html_reply_is_text_and_attachment_is_not_used():
    message = EmailMessage()
    message["From"] = "ada@example.test"
    message["To"] = "recruiting@example.test"
    message["References"] = "<outbound@example.test>"
    message.set_content("<p>Yes, thank you.</p><script>steal()</script>", subtype="html")
    message.add_attachment(
        b"PRIVATE ATTACHMENT", maintype="application", subtype="pdf", filename="cv.pdf"
    )
    parsed = parse_reply(message.as_bytes())
    assert parsed and parsed.body == "Yes, thank you."
    assert parse_reply(b"From: ada@example.test\n\nUnsolicited email") is None


def test_reply_can_arrive_before_smtp_submission_returns(http, monkeypatch):

    client, db, data = http
    application = apply(client, data)
    login(client, data)
    candidate = db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]
    principal = Principal(data["org"], data["user"])

    class FastReplySender:
        async def send(self, *, to, subject, body_text, from_address, message_id=None):
            assert message_id
            async with tenant_tx(principal) as conn:
                status = await ingest_reply(conn, principal, reply_bytes(reference=message_id))
                assert status == "received"
            return message_id

    server_mail(monkeypatch, FastReplySender())
    response = client.post(
        f"/api/candidates/{candidate}/messages",
        json={
            "to": ["ada@example.test"],
            "body_text": "Can you meet?",
        },
    )
    assert response.status_code == 201 and response.json()["status"] == "sent"
    messages = client.get(f"/api/candidates/{candidate}/messages").json()
    assert [m["direction"] for m in messages] == ["outbound", "inbound"]


def test_imap_restart_validity_size_limits_and_peek(monkeypatch):
    calls = []

    class Mailbox:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def login(self, *args):
            return "OK", []

        def select(self, name, readonly):
            assert readonly
            return "OK", []

        def response(self, name):
            return name, [b"new-validity"]

        def uid(self, *args):
            calls.append(args)
            if args[0] == "search":
                return "OK", [b"1 2 3"]
            if args[2] == "(RFC822.SIZE)":
                size = b"999999" if args[1] == "2" else b"100"
                return "OK", [b"1 (RFC822.SIZE " + size + b")"]
            assert args[2] == "(BODY.PEEK[])"
            if args[1] == "3":
                return "NO", []
            return "OK", [(b"BODY[]", reply_bytes())]

    monkeypatch.setattr("ats.core.mail_receiving.imaplib.IMAP4_SSL", Mailbox)
    cfg = Settings(imap_host="imap.example.test", imap_max_message_bytes=1024)
    validity, messages = _fetch(cfg, "old-validity", 50)
    assert validity == "new-validity"
    assert calls[0] == ("search", "UID", "1:*")
    assert [uid for uid, _ in messages] == [1, 2]  # Failed UID is retried next time.
    assert messages[1][1] is None
    assert ("fetch", "2", "(BODY.PEEK[])") not in calls
    calls.clear()
    _, messages = _fetch(cfg, "new-validity", 2)
    assert calls[0] == ("search", "UID", "3:*")
    assert messages == []
