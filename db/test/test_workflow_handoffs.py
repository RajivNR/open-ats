"""Handoffs found by walking every workflow end to end (0099)."""

from __future__ import annotations

import datetime as dt

from test_http import add_member, login
from test_http import http as http
from test_offer_chains import act, draft_offer
from test_offer_letters import applicant, sent_letter
from test_requisition_approvals import sign_in_as
from test_team_notices import notices, run

from ats.core.team_notices import notice_text


def hiring_manager(db, job):
    return db.execute("select hiring_manager_id from job where id = %s", (job,)).fetchone()[
        "hiring_manager_id"
    ]


def test_the_hiring_manager_on_the_team_is_the_jobs_hiring_manager(http):
    client, db, data = http
    login(client, data)
    harper = add_member(
        db, data["org"], "hiring_manager", f"hm-{data['slug']}@example.test", "Harper"
    )
    hana = add_member(db, data["org"], "hiring_manager", f"hm2-{data['slug']}@example.test", "Hana")
    team = f"/api/jobs/{data['job']}/team"

    assert (
        client.post(team, json={"user_id": str(harper), "role": "hiring_manager"}).status_code
        == 200
    )
    assert hiring_manager(db, data["job"]) == harper
    # A second one does not displace the first; removing the first hands over.
    assert (
        client.post(team, json={"user_id": str(hana), "role": "hiring_manager"}).status_code == 200
    )
    assert hiring_manager(db, data["job"]) == harper
    removed = client.delete(f"{team}/{harper}", params={"role": "hiring_manager"})
    assert removed.status_code == 200, removed.text
    assert hiring_manager(db, data["job"]) == hana
    assert client.delete(f"{team}/{hana}", params={"role": "hiring_manager"}).status_code == 200
    assert hiring_manager(db, data["job"]) is None
    # Another role on the team changes nothing.
    assert client.post(team, json={"user_id": str(hana), "role": "interviewer"}).status_code == 200
    assert hiring_manager(db, data["job"]) is None


def test_a_new_job_can_name_its_hiring_manager(http):
    client, db, data = http
    login(client, data)
    harper = add_member(
        db, data["org"], "hiring_manager", f"hm-{data['slug']}@example.test", "Harper"
    )
    made = client.post(
        "/api/jobs",
        json={"reference": "HM-1", "title": "Analyst", "hiring_manager_id": str(harper)},
    )
    assert made.status_code == 201, made.text
    job = made.json()["job_id"]
    assert hiring_manager(db, job) == harper
    roles = client.get(f"/api/jobs/{job}/team").json()["members"]
    assert [m["roles"] for m in roles if m["user_id"] == str(harper)] == [["hiring_manager"]]

    stranger = client.post(
        "/api/jobs",
        json={"reference": "HM-2", "title": "Analyst", "hiring_manager_id": str(data["job"])},
    )
    assert stranger.status_code == 422


def test_an_offer_chain_asks_the_hiring_manager_named_on_the_team(http):
    client, db, data = http
    application = applicant(client, data, "ada@example.test")
    login(client, data)
    harper = add_member(
        db, data["org"], "hiring_manager", f"hm-{data['slug']}@example.test", "Harper"
    )
    assert (
        client.post(
            f"/api/jobs/{data['job']}/team", json={"user_id": str(harper), "role": "hiring_manager"}
        ).status_code
        == 200
    )
    assert (
        client.put(
            "/api/settings/offer-approvals", json={"rules": [{"approver_kind": "hiring_manager"}]}
        ).status_code
        == 200
    )
    offer = draft_offer(client, application)
    submitted = act(client, application, offer, "draft", "submit")
    assert submitted.status_code == 200, submitted.text
    assert [(s["label"], s["approver_id"]) for s in submitted.json()["approval_steps"]] == [
        ("Hiring manager", str(harper))
    ]


def test_the_team_hears_when_the_candidate_signs_but_not_when_a_member_records_it(http):
    client, db, data = http
    harper_email = f"hm-{data['slug']}@example.test"
    harper = add_member(db, data["org"], "hiring_manager", harper_email, "Harper")
    db.execute("update job set hiring_manager_id = %s where id = %s", (harper, data["job"]))
    application, _offer, _base, token, _ = sent_letter(client, db, data)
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
    assert signed.status_code == 200, signed.text

    run(client)
    answered = sorted(
        (n["to_address"], n["subject"])
        for n in notices(db, data["org"])
        if n["subject"].startswith("Offer accepted")
    )
    assert answered == sorted(
        [
            (data["email"], "Offer accepted: Ada Lovelace, Engineer"),
            (harper_email, "Offer accepted: Ada Lovelace, Engineer"),
        ]
    )
    assert run(client) == 0

    # Recorded by a member, it is theirs to pass on.
    sign_in_as(client, data["email"])
    other = applicant(client, data, "grace@example.test")
    offer = draft_offer(client, other)
    from test_http import approve_offer

    act(client, other, offer, "draft", "submit")
    approve_offer(client, db, data, f"/api/applications/{other}/offers/{offer}/actions")
    assert act(client, other, offer, "approved", "extend").status_code == 200
    assert act(client, other, offer, "extended", "accept").status_code == 200
    run(client)
    assert sum(n["subject"].startswith("Offer accepted") for n in notices(db, data["org"])) == 2


def test_feedback_is_not_chased_once_the_application_has_closed(http):
    client, db, data = http
    login(client, data)

    def interviewed(email):
        application = applicant(client, data, email)
        interview = db.execute(
            "insert into interview (org_id, application_id, kind, title, status,"
            " scheduled_start, scheduled_end, timezone) values (%s, %s, 'technical',"
            " 'Technical', 'completed', now() - interval '3 hours', now() - interval '2 hours',"
            " 'Europe/London') returning id",
            (data["org"], application),
        ).fetchone()["id"]
        db.execute(
            "insert into interview_participant (org_id, interview_id, user_id, role)"
            " values (%s, %s, %s, 'interviewer')",
            (data["org"], interview, data["user"]),
        )
        return application, interview

    _, open_one = interviewed("ada@example.test")
    turned_down, _ = interviewed("grace@example.test")
    reason = db.execute(
        "select id from reason_code where org_id = %s and code = 'skills_gap'", (data["org"],)
    ).fetchone()["id"]
    assert (
        client.post(
            f"/api/applications/{turned_down}/reject", json={"reason_code_id": str(reason)}
        ).status_code
        == 200
    )
    assert run(client) == 1
    [notice] = notices(db, data["org"])
    # Only Ada's, and straight to the scorecard.
    assert "Ada Lovelace" in notice["subject"]
    assert f"?tab=interviews&interview={open_one}" in notice["body_text"]


def test_offer_answers_are_worded_for_each_outcome():
    base = {
        "candidate_name": "Ada Lovelace",
        "job_title": "Engineer",
        "first_name": "Sam",
        "org_name": "Dev Co",
        "candidate_id": "c1",
        "kind": "offer_answered",
        "due_at": None,
    }
    subject, body = notice_text({**base, "about": "declined"}, "https://ats.example.test")
    assert subject == "Offer declined: Ada Lovelace, Engineer"
    assert "https://ats.example.test/candidates/c1?tab=applications" in body
    subject, _ = notice_text({**base, "about": "accepted"}, "https://ats.example.test")
    assert subject == "Offer accepted: Ada Lovelace, Engineer"


def test_an_approvers_turn_links_to_the_offer():
    """It used to link to the workspace home, which has no approve button."""
    notice = {
        "candidate_name": "Ada Lovelace", "job_title": "Engineer", "first_name": "Sam",
        "org_name": "Dev Co", "candidate_id": "c1", "due_at": None, "about": "Hiring manager",
    }
    for kind in ("offer_step", "offer_step_reminder"):
        _, body = notice_text({**notice, "kind": kind}, "https://ats.example.test")
        assert "https://ats.example.test/candidates/c1?tab=applications" in body
        assert "You approve as: Hiring manager." in body


def test_a_days_notice_is_a_day_whatever_the_clocks_do():
    from zoneinfo import ZoneInfo

    from ats.api.routers.scheduling_public import _can_change

    # Times come back from the database in its own zone; here, London's, on the
    # morning after its clocks go back.
    start = dt.datetime(2026, 10, 25, 13, 0, tzinfo=dt.UTC).astimezone(ZoneInfo("Europe/London"))
    row = {
        "status": "booked",
        "interview_status": "scheduled",
        "scheduled_start": start,
        "expires_at": start,
        "min_notice_minutes": 24 * 60,
        "candidate_changes": 0,
    }
    can, deadline = _can_change(row, start - dt.timedelta(hours=30))
    assert can and deadline == dt.datetime(2026, 10, 24, 13, 0, tzinfo=dt.UTC)
