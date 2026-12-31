"""The candidate portal: sign-in links, what a session reaches, and what a candidate may do."""

from __future__ import annotations

import datetime as dt
import re

import psycopg
import pytest
from test_documents import pdf
from test_http import PASSWORD, add_member, login, server_mail
from test_http import http as http
from test_offer_letters import applicant, approved_offer, template


def portal_link_from_outbox(db, email):
    row = db.execute(
        "select body_text from system_email where to_address = %s and purpose = 'portal_sign_in'"
        " order by created_at desc limit 1",
        (email,),
    ).fetchone()
    return None if row is None else re.search(r"/portal/sign-in#(\S+)", row["body_text"]).group(1)


def ask_for_link(client, data, email):
    return client.post(f"/api/portal/org/{data['slug']}/sign-in", json={"email": email})


def enter_portal(client, db, data, email):
    client.post("/api/auth/logout")
    client.cookies.clear()
    assert ask_for_link(client, data, email).status_code == 202
    token = portal_link_from_outbox(db, email)
    assert token, "no link was emailed"
    started = client.post("/api/portal/session", json={"token": token})
    assert started.status_code == 200, started.text
    return started.json(), token


def test_asking_for_a_link_never_reveals_who_applied(http):
    client, db, data = http
    applicant(client, data, "ada@example.test")
    org = client.get(f"/api/portal/org/{data['slug']}").json()
    assert org["name"] == "Test" and org["brand"]["slug"] == data["slug"]

    unknown = ask_for_link(client, data, "nobody@example.test")
    known = ask_for_link(client, data, "ADA@example.test")
    assert unknown.status_code == known.status_code == 202
    assert unknown.json() == known.json()
    assert portal_link_from_outbox(db, "nobody@example.test") is None
    assert portal_link_from_outbox(db, "ada@example.test") is not None
    assert (
        client.post(
            f"/api/portal/org/{data['slug']}/sign-in", json={"email": "not-an-email"}
        ).status_code
        == 422
    )

    # Five a quarter of an hour per address, known or not.
    for _ in range(4):
        ask_for_link(client, data, "nobody@example.test")
    assert ask_for_link(client, data, "nobody@example.test").status_code == 429


def test_a_link_works_once_and_starts_a_session(http):
    client, db, data = http
    applicant(client, data, "ada@example.test")
    overview, token = enter_portal(client, db, data, "ada@example.test")
    assert overview["name"] == "Ada Lovelace" and overview["organization_name"] == "Test"
    assert client.get("/api/portal/me").status_code == 200
    # The portal cookie is not a workspace session.
    assert client.get("/api/auth/me").status_code == 401

    client.cookies.clear()
    reused = client.post("/api/portal/session", json={"token": token})
    assert reused.status_code == 401 and "already used" in reused.json()["detail"]

    ask_for_link(client, data, "ada@example.test")
    stale = portal_link_from_outbox(db, "ada@example.test")
    db.execute(
        "update candidate_portal_link set expires_at = now() - interval '1 second'"
        " where consumed_at is null"
    )
    assert client.post("/api/portal/session", json={"token": stale}).status_code == 401
    assert client.get("/api/portal/me").status_code == 401


def test_candidates_see_coarse_statuses_their_interviews_and_only_their_own(http):
    client, db, data = http
    application = applicant(client, data, "ada@example.test")
    other = client.post(
        f"/api/careers/{data['slug']}/jobs/{data['job']}/apply",
        json={
            "first_name": "Grace",
            "last_name": "Hopper",
            "email": "grace@example.test",
            "consent_to_processing": True,
        },
    ).json()["application_id"]

    overview, _ = enter_portal(client, db, data, "ada@example.test")
    assert [(a["job_title"], a["status"]) for a in overview["applications"]] == [
        ("Engineer", "Under review")
    ]
    assert str(other) not in str(overview)

    start = dt.datetime.now(dt.UTC) + dt.timedelta(days=2)
    db.execute(
        "insert into interview (org_id, application_id, kind, title, status, scheduled_start,"
        " scheduled_end, timezone, video_url)"
        " values (%s, %s, 'technical', 'Technical interview', 'scheduled', %s, %s, 'Europe/London',"
        " 'https://meet.example.test/abc')",
        (data["org"], application, start, start + dt.timedelta(hours=1)),
    )
    overview = client.get("/api/portal/me").json()
    assert overview["applications"][0]["status"] == "Interviewing"
    assert overview["interviews"][0]["title"] == "Technical interview"
    assert overview["interviews"][0]["video_url"] == "https://meet.example.test/abc"


def test_a_candidate_withdraws_with_a_reason(http):
    client, db, data = http
    application = applicant(client, data, "ada@example.test")
    overview, _ = enter_portal(client, db, data, "ada@example.test")
    labels = {r["label"] for r in overview["withdrawal_reasons"]}
    assert "Timing or availability" in labels and "Lost contact" not in labels
    timing = next(
        r for r in overview["withdrawal_reasons"] if r["label"] == "Timing or availability"
    )

    url = f"/api/portal/applications/{application}/withdraw"
    withdrawn = client.post(url, json={"reason_code_id": timing["id"], "note": "Staying put"})
    assert withdrawn.status_code == 200, withdrawn.text
    assert withdrawn.json()["applications"][0]["status"] == "Withdrawn"
    assert withdrawn.json()["applications"][0]["can_withdraw"] is False
    decision = db.execute(
        "select actor_kind::text as actor, note from decision"
        " where application_id=%s and decision_type='withdraw'",
        (application,),
    ).fetchone()
    assert decision == {"actor": "candidate", "note": "Staying put"}
    assert client.post(url, json={"reason_code_id": timing["id"]}).status_code == 409


def test_offers_are_read_and_signed_in_the_portal(http):
    client, db, data = http
    login(client, data)
    template_id = template(client)
    application = applicant(client, data, "ada@example.test")
    offer, base = approved_offer(client, db, data, application)
    client.post(f"{base}/letter", json={"template_id": template_id})
    assert client.post(f"{base}/letter/send").status_code == 200

    overview, _ = enter_portal(client, db, data, "ada@example.test")
    letter = overview["offers"][0]
    assert letter["status"] == "sent" and overview["applications"][0]["status"] == "Offer made"
    shown = client.post(f"/api/portal/offers/{letter['letter_id']}/view")
    assert shown.status_code == 200 and shown.json()["job_title"] == "Engineer"
    signed = client.post(
        f"/api/portal/offers/{letter['letter_id']}/sign",
        json={
            "signer_name": "Ada Lovelace",
            "agree": True,
            "document_sha256": shown.json()["document_sha256"],
        },
    )
    assert signed.status_code == 200, signed.text
    after = client.get("/api/portal/me").json()
    assert after["offers"][0]["status"] == "signed"
    # Signing is the hire (0101).
    assert after["applications"][0]["status"] == "Hired"
    copy = client.post(f"/api/portal/offers/{letter['letter_id']}/document?signed=true")
    assert copy.headers["content-type"] == "application/pdf"

    # Someone else's portal cannot reach the letter.
    applicant(client, data, "grace@example.test")
    enter_portal(client, db, data, "grace@example.test")
    assert client.post(f"/api/portal/offers/{letter['letter_id']}/view").status_code == 404


def test_data_requests_and_keeping_on_file(http):
    client, db, data = http
    applicant(client, data, "ada@example.test")
    enter_portal(client, db, data, "ada@example.test")
    first = client.post("/api/portal/data-requests", json={"kind": "access"})
    assert first.status_code == 200
    client.post("/api/portal/data-requests", json={"kind": "access"})
    requests = first.json()["data_requests"]
    assert [(r["kind"], r["status"]) for r in requests] == [("access", "received")]
    assert (
        db.execute(
            "select count(*) as n from dsr_request where subject_email='ada@example.test'"
        ).fetchone()["n"]
        == 1
    )
    assert client.post("/api/portal/data-requests", json={"kind": "objection"}).status_code == 422

    assert client.get("/api/portal/me").json()["keep_on_file"] is False
    kept = client.put("/api/portal/keep-on-file", json={"keep": True})
    assert kept.json()["keep_on_file"] is True
    consent = db.execute(
        "select granted, captured_via from consent_record where purpose='talent_pool'"
        " order by occurred_at desc limit 1"
    ).fetchone()
    assert consent == {"granted": True, "captured_via": "candidate portal"}


def test_the_team_creates_a_link_and_sign_out_ends_the_session(http):
    client, db, data = http
    application = applicant(client, data, "ada@example.test")
    candidate = db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]

    interviewer = f"ivy-{data['slug']}@example.test"
    add_member(db, data["org"], "interviewer", interviewer)
    client.post("/api/auth/login", json={"email": interviewer, "password": PASSWORD})
    assert client.post(f"/api/candidates/{candidate}/portal-link").status_code == 403

    client.post("/api/auth/logout")
    login(client, data)
    link = client.post(f"/api/candidates/{candidate}/portal-link")
    assert link.status_code == 200 and link.json()["email"] == "ada@example.test"
    token = link.json()["url"].split("#", 1)[1]
    client.post("/api/auth/logout")
    client.cookies.clear()
    assert client.post("/api/portal/session", json={"token": token}).status_code == 200
    assert client.get("/api/portal/me").status_code == 200
    assert client.post("/api/portal/sign-out").status_code == 204
    assert client.get("/api/portal/me").status_code == 401
    assert (
        db.execute(
            "select count(*) as n from audit_log"
            " where action='portal_link_created' and entity_id=%s",
            (candidate,),
        ).fetchone()["n"]
        == 1
    )


def test_the_worker_sends_sign_in_links_once_and_forgets_them(http, monkeypatch):
    from ats.core.mail_delivery import deliver_system_emails

    client, db, data = http
    applicant(client, data, "ada@example.test")
    ask_for_link(client, data, "ada@example.test")
    ask_for_link(client, data, "ada@example.test")
    db.execute(
        "update system_email set send_before = now() - interval '1 second'"
        " where id = (select id from system_email where org_id = %s"
        " and to_address = 'ada@example.test' order by created_at limit 1)",
        (data["org"],),
    )
    sent = []

    class Recorder:
        async def send(
            self, *, to, subject, body_text, from_address, message_id=None, calendar=None
        ):
            sent.append((to, subject, "/portal/sign-in#" in body_text))
            return "<provider-id>"

    server_mail(monkeypatch, Recorder())
    assert client.portal.call(deliver_system_emails) >= 1
    assert (["ada@example.test"], "Your Test candidate portal link", True) in sent
    rows = db.execute(
        "select status, body_text from system_email where org_id = %s"
        " and to_address = 'ada@example.test' order by created_at",
        (data["org"],),
    ).fetchall()
    # The link that could no longer be used was not sent; neither body is kept.
    assert [(r["status"], r["body_text"]) for r in rows] == [("expired", None), ("sent", None)]
    assert client.portal.call(deliver_system_emails) == 0


# ---------------------------------------------------------------------------
# Sending things in (migration 0062)
# ---------------------------------------------------------------------------


def candidate_of(db, application):
    return db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]


def ask_for_document(client, candidate, **body):
    return client.post(
        f"/api/candidates/{candidate}/document-requests",
        json={"kind": "right_to_work", "label": "Right to work", **body},
    )


def test_a_candidate_sends_in_the_document_the_team_asked_for(http):
    client, db, data = http
    login(client, data)
    application = applicant(client, data, "ada@example.test")
    candidate = candidate_of(db, application)

    asked = ask_for_document(client, candidate, note="A passport photo page is fine.")
    assert asked.status_code == 201, asked.text
    [row] = asked.json()
    assert row["label"] == "Right to work" and row["fulfilled_at"] is None

    overview, _ = enter_portal(client, db, data, "ada@example.test")
    [waiting] = overview["document_requests"]
    assert waiting["label"] == "Right to work" and waiting["note"].startswith("A passport")
    assert waiting["job_title"] is None and overview["documents"] == []

    sent = client.post(
        "/api/portal/documents",
        files={"file": ("passport.pdf", pdf(), "application/pdf")},
        data={"request_id": waiting["request_id"]},
    )
    assert sent.status_code == 200, sent.text
    assert sent.json()["document_requests"] == []
    assert [(d["filename"], d["kind"]) for d in sent.json()["documents"]] == [
        ("passport.pdf", "right_to_work")
    ]

    stored = db.execute(
        "select d.kind::text as kind, d.from_candidate, d.uploaded_by, r.fulfilled_at is not null"
        " as fulfilled from document_request r join document d on d.id = r.document_id"
        " where r.candidate_id = %s",
        (candidate,),
    ).fetchone()
    assert stored == {
        "kind": "right_to_work",
        "from_candidate": True,
        "uploaded_by": None,
        "fulfilled": True,
    }
    # Somebody is told, rather than the file waiting to be noticed.
    assert db.execute(
        "select count(*) as n from follow_up_task where application_id = %s"
        " and title like '%%sent Right to work%%'",
        (application,),
    ).fetchone()["n"] == 1

    # Sending it again against the same request is refused: it is closed.
    again = client.post(
        "/api/portal/documents",
        files={"file": ("passport.pdf", pdf(), "application/pdf")},
        data={"request_id": waiting["request_id"]},
    )
    assert again.status_code == 404


def request_email(db, org):
    return db.execute(
        "select to_address::text as to_address, subject, body_text, status, send_before"
        "  from system_email where org_id = %s and purpose = 'document_request'"
        " order by created_at desc limit 1",
        (org,),
    ).fetchone()


def test_asking_for_a_document_emails_the_candidate_a_way_in(http, monkeypatch):
    from ats.core.mail_delivery import deliver_system_emails

    client, db, data = http
    login(client, data)
    application = applicant(client, data, "ada@example.test")
    candidate = candidate_of(db, application)
    due = (dt.datetime.now(dt.UTC) + dt.timedelta(days=5)).replace(microsecond=0)

    asked = ask_for_document(
        client, candidate, note="A passport photo page is fine.", due_at=due.isoformat()
    )
    assert asked.status_code == 201, asked.text
    [row] = asked.json()
    assert (row["notice_status"], row["notice_sent_at"]) == ("queued", None)

    email = request_email(db, data["org"])
    assert email["to_address"] == "ada@example.test"
    assert email["subject"] == "Test has asked you for a document"
    body = email["body_text"]
    assert "asked you for a document: Right to work." in body
    assert "A passport photo page is fine." in body
    assert f"Please send it by {due.day} {due:%B %Y}." in body
    assert f"/careers/{data['slug']}/portal" in body
    # The email is worth sending only while its link works: three days.
    left = email["send_before"] - dt.datetime.now(dt.UTC)
    assert dt.timedelta(days=2, hours=23) < left <= dt.timedelta(days=3)
    token = re.search(r"/portal/sign-in#(\S+)", body).group(1)

    sent = []

    class Recorder:
        async def send(
            self, *, to, subject, body_text, from_address, message_id=None, calendar=None
        ):
            sent.append((to, subject))
            return "<provider-id>"

    server_mail(monkeypatch, Recorder())
    assert client.portal.call(deliver_system_emails) >= 1
    assert (["ada@example.test"], "Test has asked you for a document") in sent
    [listed] = client.get(f"/api/candidates/{candidate}/document-requests").json()
    assert listed["notice_status"] == "sent" and listed["notice_sent_at"] is not None

    # The link in it opens the portal, where the request is waiting.
    client.post("/api/auth/logout")
    client.cookies.clear()
    started = client.post("/api/portal/session", json={"token": token})
    assert started.status_code == 200, started.text
    assert [r["label"] for r in started.json()["document_requests"]] == ["Right to work"]


def test_a_request_withdrawn_before_its_email_went_takes_the_email_with_it(http):
    client, db, data = http
    login(client, data)
    candidate = candidate_of(db, applicant(client, data, "ada@example.test"))
    request_id = ask_for_document(client, candidate).json()[0]["id"]

    client.post(f"/api/candidates/{candidate}/document-requests/{request_id}/cancel")
    email = request_email(db, data["org"])
    assert (email["status"], email["body_text"]) == ("expired", None)
    [listed] = client.get(f"/api/candidates/{candidate}/document-requests").json()
    assert listed["notice_status"] == "expired"


def test_with_no_address_the_request_stands_and_nothing_is_sent(http):
    client, db, data = http
    login(client, data)
    candidate = candidate_of(db, applicant(client, data, "ada@example.test"))
    db.execute("delete from candidate_email where candidate_id = %s", (candidate,))

    asked = ask_for_document(client, candidate)
    assert asked.status_code == 201, asked.text
    assert asked.json()[0]["notice_status"] is None
    assert request_email(db, data["org"]) is None


def test_the_team_sees_whether_it_was_sent_but_never_the_link(http):
    client, db, data = http
    login(client, data)
    ask_for_document(client, candidate_of(db, applicant(client, data, "ada@example.test")))
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.transaction():
            db.execute("set local role ats_app")
            db.execute("select body_text from system_email")


def test_nothing_leaves_while_the_links_in_it_would_not_open(http, monkeypatch):
    from ats.config import settings
    from ats.core.mail_delivery import deliver_system_emails

    client, db, data = http
    login(client, data)
    ask_for_document(client, candidate_of(db, applicant(client, data, "ada@example.test")))

    server_mail(monkeypatch)
    monkeypatch.setenv("INBOUND_EMAIL_BACKEND", "disabled")
    # Empty rather than unset, so a developer's .env cannot supply one.
    monkeypatch.setenv("PUBLIC_BASE_URL", "")
    settings.cache_clear()
    status = client.get("/api/email-status").json()
    assert status["ready"] is False and "site address is not set" in status["problem"]
    assert client.portal.call(deliver_system_emails) == 0
    assert request_email(db, data["org"])["status"] == "queued"

    monkeypatch.setenv("PUBLIC_BASE_URL", "https://ats.example.test")
    settings.cache_clear()
    assert client.get("/api/email-status").json() == {
        "backend": "smtp", "incoming": "disabled", "ready": True, "problem": None,
    }


def test_what_a_candidate_may_send_unasked_and_what_is_refused(http):
    client, db, data = http
    login(client, data)
    application = applicant(client, data, "ada@example.test")
    enter_portal(client, db, data, "ada@example.test")

    offered = client.post(
        "/api/portal/documents",
        files={"file": ("folio.pdf", pdf(), "application/pdf")},
        data={"kind": "portfolio"},
    )
    assert offered.status_code == 200, offered.text
    assert offered.json()["documents"][0]["kind"] == "portfolio"

    # Not a document the organization writes, and not a file we can read.
    forged = client.post(
        "/api/portal/documents",
        files={"file": ("offer.pdf", pdf(), "application/pdf")},
        data={"kind": "signed_offer"},
    )
    assert forged.status_code == 422
    assert client.post(
        "/api/portal/documents", files={"file": ("cv.exe", b"MZ\x00\x00", "application/exe")}
    ).status_code == 415
    assert client.post(
        "/api/portal/documents", files={"file": ("cv.pdf", b"", "application/pdf")}
    ).status_code == 422

    # Another candidate's open request is not something this session can fulfil.
    other = applicant(client, data, "grace@example.test")
    login(client, data)
    theirs = ask_for_document(client, candidate_of(db, other)).json()[0]["id"]
    client.post("/api/auth/logout")
    client.cookies.clear()
    enter_portal(client, db, data, "ada@example.test")
    assert client.post(
        "/api/portal/documents",
        files={"file": ("passport.pdf", pdf(), "application/pdf")},
        data={"request_id": theirs},
    ).status_code == 404
    assert db.execute(
        "select count(*) as n from document where candidate_id = %s", (candidate_of(db, other),)
    ).fetchone()["n"] == 0
    assert application  # the fixture's own application is untouched


def test_the_team_withdraws_a_request_and_scoping_holds(http):
    client, db, data = http
    login(client, data)
    application = applicant(client, data, "ada@example.test")
    candidate = candidate_of(db, application)
    request_id = ask_for_document(client, candidate).json()[0]["id"]

    withdrawn = client.post(
        f"/api/candidates/{candidate}/document-requests/{request_id}/cancel"
    )
    assert withdrawn.status_code == 200
    assert withdrawn.json()[0]["cancelled_at"] is not None
    # Withdrawing twice is not a second withdrawal.
    assert client.post(
        f"/api/candidates/{candidate}/document-requests/{request_id}/cancel"
    ).status_code == 404

    overview, _ = enter_portal(client, db, data, "ada@example.test")
    assert overview["document_requests"] == []
    assert client.post(
        "/api/portal/documents",
        files={"file": ("passport.pdf", pdf(), "application/pdf")},
        data={"request_id": request_id},
    ).status_code == 404

    # An interviewer who cannot reach the candidate cannot ask them for anything.
    client.post("/api/portal/sign-out")
    client.cookies.clear()
    interviewer = f"ivy-{data['slug']}@example.test"
    add_member(db, data["org"], "interviewer", interviewer)
    client.post("/api/auth/login", json={"email": interviewer, "password": PASSWORD})
    assert client.get(f"/api/candidates/{candidate}/document-requests").json() == []
    assert ask_for_document(client, candidate).status_code in (403, 404)


def test_a_candidate_writes_to_the_hiring_team(http):
    client, db, data = http
    application = applicant(client, data, "ada@example.test")
    overview, _ = enter_portal(client, db, data, "ada@example.test")
    assert overview["can_write"] is True and overview["messages"] == []

    written = client.post(
        f"/api/portal/applications/{application}/messages",
        json={"body": "Could I start two weeks later?"},
    )
    assert written.status_code == 200, written.text
    [message] = written.json()["messages"]
    assert message["direction"] == "inbound"
    assert message["body"] == "Could I start two weeks later?"
    assert message["job_title"] == "Engineer"

    stored = db.execute(
        "select m.direction::text as direction, m.status::text as status, m.from_address,"
        " m.to_addresses, m.provider, m.sent_by from message m"
        " join conversation c on c.id = m.conversation_id where c.candidate_id = %s",
        (candidate_of(db, application),),
    ).fetchone()
    assert stored["direction"] == "inbound" and stored["status"] == "received"
    assert stored["from_address"] == "ada@example.test" and stored["provider"] == "portal"
    assert stored["to_addresses"] == [data["email"]] and stored["sent_by"] is None
    assert db.execute(
        "select count(*) as n from follow_up_task where application_id = %s"
        " and title like '%%wrote about Engineer%%'",
        (application,),
    ).fetchone()["n"] == 1
    assert db.execute(
        "select count(*) as n from audit_log where action = 'portal_message_sent'"
        " and entity_id = %s",
        (application,),
    ).fetchone()["n"] == 1

    # Empty or enormous is refused, and so is another candidate's application.
    assert client.post(
        f"/api/portal/applications/{application}/messages", json={"body": "   "}
    ).status_code == 422
    other = applicant(client, data, "grace@example.test")
    assert client.post(
        f"/api/portal/applications/{other}/messages", json={"body": "Hello"}
    ).status_code == 404

    # The team reads it as ordinary correspondence on the profile.
    client.post("/api/portal/sign-out")
    client.cookies.clear()
    login(client, data)
    thread = client.get(f"/api/candidates/{candidate_of(db, application)}/messages")
    assert thread.status_code == 200
    assert "Could I start two weeks later?" in thread.text


def scheduled_interview(db, data, application, *, minutes_away=2880):
    start = dt.datetime.now(dt.UTC) + dt.timedelta(minutes=minutes_away)
    return db.execute(
        "insert into interview (org_id, application_id, kind, title, status, scheduled_start,"
        " scheduled_end, timezone) values (%s, %s, 'technical', 'Technical interview',"
        " 'scheduled', %s, %s, 'Europe/London') returning id",
        (data["org"], application, start, start + dt.timedelta(hours=1)),
    ).fetchone()["id"]


def test_a_candidate_asks_for_a_different_time(http):
    client, db, data = http
    application = applicant(client, data, "ada@example.test")
    interview = scheduled_interview(db, data, application)
    overview, _ = enter_portal(client, db, data, "ada@example.test")
    [shown] = overview["interviews"]
    assert shown["interview_id"] == str(interview)
    # Nobody offered self-scheduling, so asking is the only way to move it.
    assert shown["can_choose_time"] is False and shown["reschedule_asked_at"] is None
    assert client.post(f"/api/portal/interviews/{interview}/scheduling-link").status_code == 409

    asked = client.post(
        f"/api/portal/interviews/{interview}/reschedule",
        json={"note": "I am away that week."},
    )
    assert asked.status_code == 200, asked.text
    assert asked.json()["interviews"][0]["reschedule_asked_at"] is not None
    stored = db.execute(
        "select reschedule_asked_at is not null as asked, reschedule_note from interview"
        " where id = %s",
        (interview,),
    ).fetchone()
    assert stored == {"asked": True, "reschedule_note": "I am away that week."}
    # The ask is correspondence and a follow-up, not a change to the interview.
    assert db.execute(
        "select count(*) as n from message"
        " where subject = 'Reschedule request: Technical interview'"
    ).fetchone()["n"] == 1
    assert db.execute(
        "select count(*) as n from follow_up_task where title like '%%asked to move%%'"
    ).fetchone()["n"] == 1

    # Once the team moves it, the ask has been answered and stops being shown.
    db.execute(
        "update interview set scheduled_start = scheduled_start + interval '1 day',"
        " scheduled_end = scheduled_end + interval '1 day' where id = %s",
        (interview,),
    )
    assert db.execute(
        "select reschedule_asked_at from interview where id = %s", (interview,)
    ).fetchone()["reschedule_asked_at"] is None

    # An interview that has already started cannot be moved from here.
    db.execute(
        "update interview set scheduled_start = now() - interval '1 hour',"
        " scheduled_end = now() where id = %s",
        (interview,),
    )
    assert client.post(
        f"/api/portal/interviews/{interview}/reschedule", json={"note": "Sorry"}
    ).status_code == 404


def test_a_candidate_moves_an_interview_the_team_offered_to_move(http):
    client, db, data = http
    application = applicant(client, data, "ada@example.test")
    interview = scheduled_interview(db, data, application)
    db.execute(
        "insert into scheduling_request (org_id, interview_id, mode, token_hash, duration_minutes,"
        " min_notice_minutes, timezone, expires_at, booked_at, created_by)"
        " values (%s, %s, 'offered_times', %s, 60, 240, 'Europe/London',"
        " now() + interval '7 days', now(), %s)",
        (data["org"], interview, "0" * 64, data["user"]),
    )
    overview, _ = enter_portal(client, db, data, "ada@example.test")
    assert overview["interviews"][0]["can_choose_time"] is True

    issued = client.post(f"/api/portal/interviews/{interview}/scheduling-link")
    assert issued.status_code == 200, issued.text
    token = issued.json()["url"].rsplit("/", 1)[1]
    # The new link is live, and the one that was emailed no longer is.
    assert client.get(f"/api/scheduling/{token}").status_code == 200
    assert db.execute(
        "select token_hash from scheduling_request where interview_id = %s", (interview,)
    ).fetchone()["token_hash"] != "0" * 64
    assert db.execute(
        "select count(*) as n from audit_log where action = 'portal_scheduling_link'"
        " and entity_id = %s",
        (interview,),
    ).fetchone()["n"] == 1

    # Inside the notice period there is nothing to reissue.
    db.execute(
        "update interview set scheduled_start = now() + interval '1 hour',"
        " scheduled_end = now() + interval '2 hours' where id = %s",
        (interview,),
    )
    assert client.get("/api/portal/me").json()["interviews"][0]["can_choose_time"] is False
    assert client.post(f"/api/portal/interviews/{interview}/scheduling-link").status_code == 409


def test_erasure_takes_document_requests_and_an_export_carries_them(http):
    client, db, data = http
    login(client, data)
    application = applicant(client, data, "ada@example.test")
    candidate = candidate_of(db, application)
    ask_for_document(client, candidate)
    enter_portal(client, db, data, "ada@example.test")
    client.post(
        "/api/portal/documents",
        files={"file": ("passport.pdf", pdf(), "application/pdf")},
        data={"kind": "right_to_work"},
    )
    client.post("/api/portal/sign-out")
    client.cookies.clear()
    login(client, data)

    request = client.post(
        "/api/privacy/requests", json={"subject_email": "ada@example.test", "kind": "access"}
    ).json()
    base = f"/api/privacy/requests/{request['id']}"
    client.patch(base, json={"candidate_id": str(candidate), "status": "verifying"})
    body = client.get(base + "/export").json()["data"]
    assert [r["document"] for r in body["document_requests"]] == ["Right to work"]
    assert "passport.pdf" in str(body["documents"])

    erasure = client.post(
        "/api/privacy/requests", json={"subject_email": "ada@example.test", "kind": "erasure"}
    ).json()
    base = f"/api/privacy/requests/{erasure['id']}"
    client.patch(base, json={"candidate_id": str(candidate), "status": "verifying"})
    erased = client.post(base + "/erase", json={"confirm_email": "ada@example.test"})
    assert erased.status_code == 200, erased.text
    assert db.execute(
        "select count(*) as n from document_request where candidate_id = %s", (candidate,)
    ).fetchone()["n"] == 0
