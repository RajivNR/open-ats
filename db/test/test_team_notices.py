"""Emails to the team member something waits on (migration 0072)."""

from __future__ import annotations

from test_http import add_member, login
from test_http import http as http
from test_offer_letters import applicant
from test_requisition_approvals import draft_job, require, sign_in_as, team


def run(client):
    from ats.core.team_notices import send_team_notices

    return client.portal.call(send_team_notices)


def notices(db, org):
    return db.execute(
        "select to_address::text as to_address, subject, body_text from system_email"
        " where org_id = %s and purpose = 'team_notice' order by created_at",
        (org,),
    ).fetchall()


def candidate_of(db, application):
    return db.execute(
        "select candidate_id from application where id = %s", (application,)
    ).fetchone()["candidate_id"]


def follow_up(db, data, application, assignee, title="Reply to Ada", age="0 minutes"):
    db.execute(
        "insert into follow_up_task"
        " (org_id, application_id, assignee_id, title, due_at, created_at)"
        " values (%s, %s, %s, %s, now() + interval '1 day', now() - %s::interval)",
        (data["org"], application, assignee, title, age),
    )


def test_a_follow_up_is_emailed_to_the_person_it_waits_on_once(http):
    client, db, data = http
    login(client, data)
    application = applicant(client, data, "ada@example.test")
    follow_up(db, data, application, data["user"])

    assert run(client) == 1
    [notice] = notices(db, data["org"])
    assert notice["to_address"] == data["email"]
    assert notice["subject"] == "Follow-up: Reply to Ada"
    link = f"https://ats.example.test/candidates/{candidate_of(db, application)}"
    assert link in notice["body_text"] and "Ada Lovelace, Engineer." in notice["body_text"]
    assert run(client) == 0

    # One already days old when this arrived is not announced now.
    follow_up(db, data, application, data["user"], title="Old news", age="3 days")
    assert run(client) == 0


def test_someone_who_turned_them_off_is_not_emailed(http):
    client, db, data = http
    login(client, data)
    assert client.get("/api/account/notifications").json()["email"] is True
    assert client.put("/api/account/notifications", json={"email": False}).json()["email"] is False
    assert client.get("/api/account/notifications").json()["email"] is False

    follow_up(db, data, applicant(client, data, "ada@example.test"), data["user"])
    assert run(client) == 0 and notices(db, data["org"]) == []


def test_an_offer_waiting_for_approval_goes_to_the_other_administrators(http):
    client, db, data = http
    login(client, data)
    other = f"other-{data['slug']}@example.test"
    add_member(db, data["org"], "admin", other)
    add_member(db, data["org"], "recruiter", f"rec-{data['slug']}@example.test")
    application = applicant(client, data, "ada@example.test")
    offer = client.post(
        f"/api/applications/{application}/offers",
        json={"base_salary": "85000", "currency": "GBP", "pay_interval": "year"},
    ).json()
    submitted = client.post(
        f"/api/applications/{application}/offers/{offer['id']}/actions",
        json={"expected_status": "draft", "action": "submit"},
    )
    assert submitted.status_code == 200, submitted.text

    # Its author and the recruiter are not asked; the other administrator is.
    assert run(client) == 1
    [notice] = notices(db, data["org"])
    assert notice["to_address"] == other
    assert notice["subject"] == "Offer to approve: Ada Lovelace, Engineer"
    assert "?tab=applications" in notice["body_text"]


def test_a_requisition_asks_each_approver_in_their_turn(http):
    client, db, data = http
    people = team(db, data)
    login(client, data)
    require(client, [people["director"], people["finance"]])
    sign_in_as(client, people["recruiter_email"])
    job = draft_job(client)
    submitted = client.post(
        f"/api/jobs/{job}/approval/submit",
        json={"approver_ids": [people["director"], people["finance"]]},
    )
    assert submitted.status_code == 200, submitted.text

    assert run(client) == 1
    assert [(n["to_address"], n["subject"]) for n in notices(db, data["org"])] == [
        (people["director_email"], "Approval needed: Platform Engineer")
    ]

    sign_in_as(client, people["director_email"])
    decided = client.post(f"/api/jobs/{job}/approval/decision", json={"approve": True})
    assert decided.status_code == 200, decided.text
    assert run(client) == 1
    assert notices(db, data["org"])[-1]["to_address"] == people["finance_email"]


def test_feedback_owed_after_an_interview_is_nudged_once_and_only_while_recent(http):
    client, db, data = http
    login(client, data)
    application = applicant(client, data, "ada@example.test")

    def interview(title, ended_hours_ago):
        interview_id = db.execute(
            "insert into interview (org_id, application_id, kind, title, status, scheduled_start,"
            " scheduled_end, timezone) values (%s, %s, 'technical', %s, 'completed',"
            " now() - make_interval(hours => %s + 1), now() - make_interval(hours => %s),"
            " 'Europe/London') returning id",
            (data["org"], application, title, ended_hours_ago, ended_hours_ago),
        ).fetchone()["id"]
        db.execute(
            "insert into interview_participant (org_id, interview_id, user_id, role)"
            " values (%s, %s, %s, 'interviewer')",
            (data["org"], interview_id, data["user"]),
        )

    interview("Technical interview", 2)
    interview("Last week's interview", 24 * 5)
    assert run(client) == 1
    [notice] = notices(db, data["org"])
    assert notice["subject"] == "Feedback owed: Technical interview with Ada Lovelace"
    assert "?tab=interviews" in notice["body_text"]
    assert run(client) == 0


def test_without_the_site_address_nothing_is_written(http, monkeypatch):
    from ats.config import settings

    client, db, data = http
    login(client, data)
    follow_up(db, data, applicant(client, data, "ada@example.test"), data["user"])
    monkeypatch.setenv("PUBLIC_BASE_URL", "")
    settings.cache_clear()
    assert run(client) == 0 and notices(db, data["org"]) == []
    # And it is still owed once there is one.
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://ats.example.test")
    settings.cache_clear()
    assert run(client) == 1


def test_a_notice_whose_reason_has_gone_never_leaves_the_outbox(http):
    """Mail waits while it cannot leave; by then the follow-up may be done (0085)."""
    from ats.core.mail_delivery import deliver_system_emails

    client, db, data = http
    login(client, data)
    application = applicant(client, data, "ada@example.test")
    follow_up(db, data, application, data["user"], title="Done meanwhile")
    follow_up(db, data, application, data["user"], title="Still to do")
    assert run(client) == 2
    db.execute("update follow_up_task set completed_at = now() where title = 'Done meanwhile'")

    # Nothing can be sent here (no mail account), but settled notices expire first.
    client.portal.call(deliver_system_emails)
    rows = db.execute(
        "select subject, status, body_text is null as cleared from system_email"
        " where org_id = %s and purpose = 'team_notice' order by subject",
        (data["org"],),
    ).fetchall()
    assert [(r["subject"], r["status"], r["cleared"]) for r in rows] == [
        ("Follow-up: Done meanwhile", "expired", True),
        ("Follow-up: Still to do", "queued", False),
    ]


def test_the_submitter_hears_how_a_requisition_was_decided(http):
    client, db, data = http
    people = team(db, data)
    login(client, data)
    require(client, [people["director"]])
    sign_in_as(client, people["recruiter_email"])
    job = draft_job(client)
    assert client.post(
        f"/api/jobs/{job}/approval/submit", json={"approver_ids": [people["director"]]}
    ).status_code == 200
    assert run(client) == 1

    sign_in_as(client, people["director_email"])
    assert client.post(
        f"/api/jobs/{job}/approval/decision", json={"approve": True}
    ).status_code == 200
    assert run(client) == 1
    notice = notices(db, data["org"])[-1]
    assert (notice["to_address"], notice["subject"]) == (
        people["recruiter_email"], "Approved: Platform Engineer",
    )
    assert f"/jobs/{job}/settings" in notice["body_text"]
    assert run(client) == 0


def test_an_offers_author_hears_it_was_approved(http):
    client, db, data = http
    login(client, data)
    author_email = f"author-{data['slug']}@example.test"
    add_member(db, data["org"], "recruiter", author_email, "Ann Author")
    db.execute(
        "insert into job_team_member (org_id, job_id, user_id, role)"
        " select %s, %s, id, 'recruiter' from app_user where email = %s",
        (data["org"], data["job"], author_email),
    )
    application = applicant(client, data, "ada@example.test")
    sign_in_as(client, author_email)
    offer = client.post(
        f"/api/applications/{application}/offers",
        json={"base_salary": "85000", "currency": "GBP", "pay_interval": "year"},
    ).json()
    assert client.post(
        f"/api/applications/{application}/offers/{offer['id']}/actions",
        json={"expected_status": "draft", "action": "submit"},
    ).status_code == 200
    sign_in_as(client, data["email"])
    assert client.post(
        f"/api/applications/{application}/offers/{offer['id']}/actions",
        json={"expected_status": "pending_approval", "action": "approve"},
    ).status_code == 200

    run(client)
    mine = [n for n in notices(db, data["org"]) if n["to_address"] == author_email]
    assert [n["subject"] for n in mine] == ["Offer approved: Ada Lovelace, Engineer"]


def test_a_data_request_goes_to_every_owner_and_administrator(http):
    client, db, data = http
    login(client, data)
    other = f"privacy-{data['slug']}@example.test"
    add_member(db, data["org"], "admin", other)
    add_member(db, data["org"], "recruiter", f"rec-{data['slug']}@example.test")
    application = applicant(client, data, "ada@example.test")
    db.execute(
        "insert into dsr_request (org_id, candidate_id, subject_email, kind, due_at)"
        " select org_id, candidate_id, 'ada@example.test', 'erasure', now() + interval '30 days'"
        " from application where id = %s",
        (application,),
    )
    assert run(client) == 2
    sent = notices(db, data["org"])
    assert sorted(n["to_address"] for n in sent) == sorted([data["email"], other])
    assert sent[0]["subject"] == "Data request: Ada Lovelace asked for their data to be deleted"
    assert "/privacy" in sent[0]["body_text"] and "must be answered by" in sent[0]["body_text"]


def test_the_job_hears_when_a_panels_feedback_is_all_in(http):
    client, db, data = http
    login(client, data)
    application = applicant(client, data, "ada@example.test")
    ivy = add_member(db, data["org"], "interviewer", "ivy.panel@example.test", "Ivy")
    interview = db.execute(
        "insert into interview (org_id, application_id, kind, title, status, scheduled_start,"
        " scheduled_end, timezone) values (%s, %s, 'technical', 'Technical interview',"
        " 'completed', now() - interval '3 hours', now() - interval '2 hours', 'Europe/London')"
        " returning id",
        (data["org"], application),
    ).fetchone()["id"]
    db.execute(
        "insert into interview_participant (org_id, interview_id, user_id, role)"
        " values (%s, %s, %s, 'interviewer')",
        (data["org"], interview, ivy),
    )

    def panel_done():
        return [n for n in notices(db, data["org"]) if n["subject"].startswith("Ready to decide")]

    run(client)
    assert panel_done() == []  # Ivy's scorecard is still owed.
    db.execute(
        "insert into scorecard (org_id, application_id, interview_id, template_id,"
        " submitted_by, overall, submitted_at) select %s, %s, %s, t.id, %s, 'yes', now()"
        " from scorecard_template t where t.org_id = %s limit 1",
        (data["org"], application, interview, ivy, data["org"]),
    )
    run(client)
    [notice] = panel_done()
    assert notice["to_address"] == data["email"]
    assert notice["subject"] == "Ready to decide: Ada Lovelace, Engineer"
    assert f"/applications/{application}/debrief" in notice["body_text"]
    run(client)
    assert len(panel_done()) == 1  # Once per stage.
