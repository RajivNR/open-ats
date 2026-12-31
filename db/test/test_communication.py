"""Talking to candidates, continued (0097): send later, quiet hours, templates,
snippets, the team inbox and one email to many people."""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

from test_http import add_member, apply, login, switch_user
from test_http import http as http

from ats.core.merge_fields import render, unfilled
from ats.core.send_times import QuietHours, local_to_utc, next_allowed

LONDON = ZoneInfo("Europe/London")


def at(text, tz=LONDON):
    return dt.datetime.fromisoformat(text).replace(tzinfo=tz)


def test_quiet_hours_wait_for_the_next_working_morning():
    hours = QuietHours(19, 8, skip_weekends=True)
    # Thursday 22:00 waits for Friday 08:00.
    assert next_allowed(at("2026-10-15T22:00"), LONDON, hours) == at("2026-10-16T08:00")
    # Friday 07:30 waits half an hour.
    assert next_allowed(at("2026-10-16T07:30"), LONDON, hours) == at("2026-10-16T08:00")
    # Friday 20:00 waits for Monday.
    assert next_allowed(at("2026-10-16T20:00"), LONDON, hours) == at("2026-10-19T08:00")
    # Saturday noon too.
    assert next_allowed(at("2026-10-17T12:00"), LONDON, hours) == at("2026-10-19T08:00")
    # Inside working hours, it goes now.
    assert next_allowed(at("2026-10-15T10:00"), LONDON, hours) is None
    # Weekends allowed: Saturday noon goes now.
    assert next_allowed(at("2026-10-17T12:00"), LONDON, QuietHours(19, 8, False)) is None


def test_a_local_time_is_the_candidates_own():
    kolkata = ZoneInfo("Asia/Kolkata")
    assert local_to_utc(dt.datetime(2026, 10, 20, 9, 0), kolkata) == dt.datetime(
        2026, 10, 20, 3, 30, tzinfo=dt.UTC
    )


def test_placeholders_are_filled_or_named():
    text, missing = render(
        "Hi {{candidate_first_name}}, about {{ job_title }} from {{sender_name}}",
        {"candidate_first_name": "Ada", "job_title": "", "sender_name": "Riley"},
    )
    assert text == "Hi Ada, about {{ job_title }} from Riley"
    assert missing == ["job_title"]
    assert render("{{shoe_size}}", {"shoe_size": "9"})[1] == ["shoe_size"]
    assert unfilled("Hello {{a}}", None, "{{b}} and {{a}}") == ["a", "b"]


def candidate_of(db, application):
    return db.execute(
        "select candidate_id from application where id = %s", (application,)
    ).fetchone()["candidate_id"]


def send(client, candidate, **fields):
    return client.post(
        f"/api/candidates/{candidate}/messages",
        json={"to": ["ada@example.test"], "subject": "Hello", "body_text": "Hi Ada", **fields},
    )


def test_a_message_can_wait_for_a_time_and_be_cancelled(http):
    client, db, data = http
    candidate = candidate_of(db, apply(client, data))
    db.execute("update candidate set timezone = 'Asia/Kolkata' where id = %s", (candidate,))
    login(client, data)
    later = (dt.datetime.now(ZoneInfo("Asia/Kolkata")) + dt.timedelta(days=1)).replace(
        hour=9, minute=0, second=0, microsecond=0, tzinfo=None
    )
    sent = send(client, candidate, send_at_local=later.isoformat())
    assert sent.status_code == 201, sent.text
    message = sent.json()
    assert message["status"] == "queued"
    waits = dt.datetime.fromisoformat(message["send_after"])
    assert waits == later.replace(tzinfo=ZoneInfo("Asia/Kolkata"))
    outbox = db.execute(
        "select message_id from sendable_messages(true, 1000) where org_id = %s", (data["org"],)
    ).fetchall()
    assert outbox == []

    url = f"/api/candidates/{candidate}/messages/{message['id']}"
    assert client.post(f"{url}/retry").status_code == 409
    cancelled = client.post(f"{url}/cancel")
    assert cancelled.status_code == 200 and cancelled.json()["cancelled_at"]
    assert client.post(f"{url}/cancel").status_code == 409

    past = (dt.datetime.now() - dt.timedelta(hours=30)).replace(microsecond=0)
    assert send(client, candidate, send_at_local=past.isoformat()).status_code == 422


def test_quiet_hours_hold_a_late_email_unless_sent_anyway(http):
    client, db, data = http
    candidate = candidate_of(db, apply(client, data))
    db.execute("update candidate set timezone = 'UTC' where id = %s", (candidate,))
    login(client, data)
    hour = dt.datetime.now(dt.UTC).hour
    saved = client.put(
        "/api/settings/messaging",
        json={
            "quiet_hours": True,
            "quiet_start": hour,
            "quiet_end": (hour + 2) % 24,
            "skip_weekends": False,
        },
    )
    assert saved.status_code == 200, saved.text
    told = client.get(f"/api/candidates/{candidate}/send-time").json()
    assert told["timezone"] == "UTC" and told["quiet_hours"] is True
    expected = dt.datetime.now(dt.UTC).replace(minute=0, second=0, microsecond=0) + dt.timedelta(
        hours=2
    )
    assert dt.datetime.fromisoformat(told["would_send_at"]) == expected

    held = send(client, candidate).json()
    assert dt.datetime.fromisoformat(held["send_after"]) == expected
    anyway = send(client, candidate, send_now=True).json()
    assert anyway["send_after"] is None

    assert (
        client.put(
            "/api/settings/messaging", json={"quiet_hours": True, "quiet_start": 8, "quiet_end": 8}
        ).status_code
        == 422
    )


def test_nothing_goes_with_a_placeholder_left_in_it(http):
    client, db, data = http
    candidate = candidate_of(db, apply(client, data))
    login(client, data)
    refused = send(client, candidate, body_text="Hi {{candidate_first_name}}, re {{job_title}}")
    assert refused.status_code == 422
    assert "{{candidate_first_name}}, {{job_title}}" in refused.json()["detail"]


def test_personal_templates_are_their_authors_alone(http):
    client, db, data = http
    rita = f"rita-{data['slug']}@example.test"
    add_member(db, data["org"], "recruiter", rita, "Rita Recruiter")
    add_member(db, data["org"], "recruiter", f"sam-{data['slug']}@example.test", "Sam")
    switch_user(client, rita)
    made = client.post(
        "/api/email-templates",
        json={
            "name": "My screen invite",
            "subject": "A quick call, {{candidate_first_name}}?",
            "body_md": "Hi {{candidate_first_name}}, could we talk?",
            "kind": "interview_invite",
            "stage_kind": "screen",
        },
    )
    assert made.status_code == 201, made.text
    mine = [t for t in client.get("/api/email-templates").json() if t["personal"]]
    assert [(t["name"], t["stage_kind"]) for t in mine] == [("My screen invite", "screen")]
    assert (
        client.post(
            "/api/email-templates",
            json={"name": "My screen invite", "subject": "x", "body_md": "y"},
        ).status_code
        == 409
    )
    # A recruiter cannot make a shared one.
    assert (
        client.post(
            "/api/settings/email-templates",
            json={"name": "Everyone's", "subject": "x", "body_md": "y"},
        ).status_code
        == 403
    )

    switch_user(client, f"sam-{data['slug']}@example.test")
    assert not any(t["personal"] for t in client.get("/api/email-templates").json())
    assert (
        client.put(
            f"/api/email-templates/{made.json()['id']}",
            json={"name": "Mine now", "subject": "x", "body_md": "y"},
        ).status_code
        == 404
    )
    assert client.delete(f"/api/email-templates/{made.json()['id']}").status_code == 404

    # Automation never sends a personal template.
    switch_user(client, data["email"])
    own = client.post(
        "/api/email-templates", json={"name": "Admin's own", "subject": "x", "body_md": "y"}
    ).json()
    refused = client.post(
        "/api/automation/rules",
        json={
            "name": "Invite",
            "trigger": "stage_entered",
            "action": "email_candidate",
            "template_id": own["id"],
        },
    )
    assert refused.status_code == 422, refused.text
    assert "shared template" in refused.text

    switch_user(client, rita)
    assert client.delete(f"/api/email-templates/{made.json()['id']}").status_code == 204


def test_snippets_are_personal_unless_an_administrator_shares_them(http):
    client, db, data = http
    rita = f"rita-{data['slug']}@example.test"
    add_member(db, data["org"], "recruiter", rita, "Rita Recruiter")
    login(client, data)
    shared = client.post(
        "/api/email-snippets",
        json={
            "name": "Directions",
            "body": "We are at 2 Market Street, by the station.",
            "shared": True,
        },
    )
    assert shared.status_code == 201 and shared.json()["shared"]
    switch_user(client, rita)
    assert (
        client.post(
            "/api/email-snippets", json={"name": "Mine", "body": "x", "shared": True}
        ).status_code
        == 403
    )
    own = client.post("/api/email-snippets", json={"name": "Sign-off", "body": "Best, Rita"})
    assert own.status_code == 201
    listed = {s["name"]: s["editable"] for s in client.get("/api/email-snippets").json()}
    assert listed == {"Sign-off": True, "Directions": False}
    assert client.delete(f"/api/email-snippets/{shared.json()['id']}").status_code == 404
    names = [p["name"] for p in client.get("/api/email-placeholders").json()]
    assert "sender_first_name" in names and "job_title" in names


def reply(db, data, candidate, when=None, body="Thanks! Is the role hybrid?"):
    conversation = db.execute(
        "select id from conversation where candidate_id = %s", (candidate,)
    ).fetchone()
    if conversation is None:
        conversation = db.execute(
            "insert into conversation (org_id, candidate_id, subject) values (%s, %s, 'Hello')"
            " returning id",
            (data["org"], candidate),
        ).fetchone()
    db.execute(
        "insert into message (org_id, conversation_id, direction, status, from_address,"
        " to_addresses, subject, body_text, created_at)"
        " values (%s, %s, 'inbound', 'received', 'ada@example.test', '{jobs@example.test}',"
        " 'Re: Hello', %s, coalesce(%s, now()))",
        (data["org"], conversation["id"], body, when),
    )
    return conversation["id"]


def test_replies_wait_in_the_inbox_of_the_jobs_recruiter_until_answered(http):
    client, db, data = http
    candidate = candidate_of(db, apply(client, data))
    rita_email = f"rita-{data['slug']}@example.test"
    rita = add_member(db, data["org"], "recruiter", rita_email, "Rita Recruiter")
    db.execute(
        "insert into job_team_member (org_id, job_id, user_id, role)"
        " values (%s, %s, %s, 'recruiter')",
        (data["org"], data["job"], rita),
    )
    conversation = reply(db, data, candidate)

    switch_user(client, rita_email)
    assert client.get("/api/inbox/count").json() == {"mine": 1, "everyone": 1}
    [thread] = client.get("/api/inbox").json()
    assert thread["candidate_name"] == "Ada Lovelace" and thread["job_title"] == "Engineer"
    assert thread["from_candidate"] and thread["waiting_since"]
    assert thread["assignee_name"] == "Rita Recruiter" and not thread["assigned"]
    assert "Is the role hybrid?" in thread["preview"]

    # The owner sees it as waiting on someone else, not theirs.
    switch_user(client, data["email"])
    assert client.get("/api/inbox/count").json() == {"mine": 0, "everyone": 1}
    given = client.put(f"/api/inbox/{conversation}/assignee", json={"user_id": str(data["user"])})
    assert given.status_code == 200 and given.json()["assigned"]
    assert client.get("/api/inbox/count").json()["mine"] == 1
    interviewer = add_member(db, data["org"], "interviewer", f"i-{data['slug']}@example.test")
    assert (
        client.put(
            f"/api/inbox/{conversation}/assignee", json={"user_id": str(interviewer)}
        ).status_code
        == 422
    )

    # Answering is handling it.
    assert send(client, candidate, body_text="Yes, three days in the office.").status_code == 201
    assert client.get("/api/inbox", params={"show": "waiting"}).json() == []
    reply(db, data, candidate, body="Great, and the salary?")
    assert len(client.get("/api/inbox", params={"show": "waiting"}).json()) == 1
    done = client.post(f"/api/inbox/{conversation}/handled", json={"handled": True})
    assert done.json()["waiting_since"] is None and done.json()["handled_by_name"] == "Owner"
    assert client.get("/api/inbox/count").json()["everyone"] == 0
    [everything] = client.get("/api/inbox", params={"show": "all"}).json()
    assert everything["messages"] == 3
    again = client.post(f"/api/inbox/{conversation}/handled", json={"handled": False})
    assert again.json()["waiting_since"]


def test_an_unanswered_reply_is_raised_after_two_working_days(http):
    client, db, data = http
    candidate = candidate_of(db, apply(client, data))
    reply(db, data, candidate, when=dt.datetime.now(dt.UTC) - dt.timedelta(days=5))
    db.execute("update app_user set email_notifications = true where id = %s", (data["user"],))

    def run():
        from ats.core.email_config import site_address
        from ats.db import unscoped_tx

        async def go():
            async with unscoped_tx() as conn:
                row = await (
                    await conn.execute("select inbox_reminders(%s, 200) as n", (site_address(),))
                ).fetchone()
            return row["n"]

        return client.portal.call(go)

    assert run() >= 1 and run() == 0
    [told] = db.execute(
        "select to_address::text as to_address, subject, body_text from system_email"
        " where org_id = %s and purpose = 'inbox_reminder'",
        (data["org"],),
    ).fetchall()
    assert told["to_address"] == data["email"]
    assert told["subject"] == "Waiting for a reply: Ada Lovelace"
    assert "/inbox" in told["body_text"]


def test_one_email_to_many_fills_each_copy_and_names_who_was_left_out(http):
    client, db, data = http
    ada = candidate_of(db, apply(client, data))
    login(client, data)
    bo = client.post(
        "/api/candidates",
        json={"first_name": "Bo", "last_name": "Chen", "email": "bo@example.test"},
    )
    assert bo.status_code in (200, 201), bo.text
    bo = bo.json()["candidate"]["id"]
    cy = client.post(
        "/api/candidates", json={"first_name": "Cy", "last_name": "Dee", "email": "cy@example.test"}
    ).json()["candidate"]["id"]
    db.execute(
        "insert into consent_record (org_id, candidate_id, purpose, granted, captured_via)"
        " values (%s, %s, 'marketing', false, 'outreach_stop_link')",
        (data["org"], cy),
    )
    email = {
        "candidate_ids": [str(ada), bo, cy],
        "subject": "{{job_title}} at {{organization_name}}",
        "body_text": (
            "Hi {{candidate_first_name}},\n\nNews about {{job_title}}.\n\n{{sender_first_name}}"
        ),
    }
    shown = client.post("/api/messages/bulk/preview", json=email)
    assert shown.status_code == 200, shown.text
    preview = shown.json()
    assert preview["ready"] == 1
    [sample] = preview["samples"]
    assert sample["subject"] == "Engineer at Test" and sample["body_text"].startswith("Hi Ada,")
    reasons = {s["name"]: s["reason"] for s in preview["skipped"]}
    assert reasons == {
        "Bo Chen": "Nothing to fill {{job_title}}.",
        "Cy Dee": "They asked not to be contacted.",
    }

    result = client.post("/api/messages/bulk", json=email).json()
    assert (result["sent"], result["scheduled"], len(result["skipped"])) == (1, 0, 2)
    [queued] = db.execute(
        "select m.to_addresses, m.body_text, b.sent, jsonb_array_length(b.skipped) as skipped"
        " from message m join message_batch b on b.id = m.batch_id where b.id = %s",
        (result["batch_id"],),
    ).fetchall()
    assert queued["to_addresses"] == ["ada@example.test"] and queued["sent"] == 1
    assert queued["body_text"].endswith("Owner") and queued["skipped"] == 2

    # Without the job in it, Bo gets one too.
    plain = {
        **email,
        "subject": "News from {{organization_name}}",
        "body_text": "Hi {{candidate_first_name}}",
    }
    assert client.post("/api/messages/bulk", json=plain).json()["sent"] == 2

    interviewer = f"i-{data['slug']}@example.test"
    add_member(db, data["org"], "interviewer", interviewer)
    switch_user(client, interviewer)
    assert client.post("/api/messages/bulk/preview", json=email).status_code == 403


def test_a_cancelled_reply_leaves_the_thread_waiting(http):
    client, db, data = http
    candidate = candidate_of(db, apply(client, data))
    conversation = reply(db, data, candidate)
    login(client, data)
    later = (dt.datetime.now(dt.UTC) + dt.timedelta(days=1)).replace(tzinfo=None, microsecond=0)
    queued = send(client, candidate, send_at_local=later.isoformat()).json()
    assert client.get("/api/inbox", params={"show": "waiting"}).json() == []
    client.post(f"/api/candidates/{candidate}/messages/{queued['id']}/cancel")
    [thread] = client.get("/api/inbox", params={"show": "waiting"}).json()
    assert thread["conversation_id"] == str(conversation)
    assert thread["preview"] == "Thanks! Is the role hybrid?"
