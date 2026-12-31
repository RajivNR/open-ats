"""What administrators decide about interview recording, sharing with the
panel, marked moments, and the candidate answering in the portal (0090)."""

import re

from test_candidate_portal import enter_portal
from test_http import add_member, login, switch_user
from test_http import http as http
from test_interview_recordings import panelist, queued, start, upload
from test_invites import rows, scheduled
from test_overview import apply_as, book

SETTING = "/api/settings/interview-recording"


def setting(client, **changes):
    body = {"mode": "all", "retention_days": 30, "panel_sharing": False,
            "ask_in_invites": False, **changes}
    response = client.put(SETTING, json=body)
    assert response.status_code == 200, response.text
    return response.json()


def test_administrators_decide_what_may_be_recorded_and_for_how_long(http):
    client, db, data = http
    application = apply_as(client, data, "Sita", "sita.rc@example.test")
    interview = book(db, data, application, data["user"], when="-1 hour")
    login(client, data)
    shown = client.get(SETTING).json()
    assert {key: shown[key] for key in (
        "mode", "retention_days", "panel_sharing", "ask_in_invites", "transcripts")} == {
        "mode": "all", "retention_days": 30, "panel_sharing": False, "ask_in_invites": False,
        "transcripts": False}

    memo = start(client, interview).json()
    upload(client, interview, memo["id"], 0, b"memo")
    planned = db.execute("select expires_at from interview_recording where id=%s",
                         (memo["id"],)).fetchone()["expires_at"]
    # Shorter shortens what exists; longer never extends it.
    setting(client, retention_days=7)
    shorter = db.execute("select expires_at from interview_recording where id=%s",
                         (memo["id"],)).fetchone()["expires_at"]
    assert round((planned - shorter).total_seconds() / 86400) == 23
    setting(client, retention_days=90)
    assert db.execute("select expires_at from interview_recording where id=%s",
                      (memo["id"],)).fetchone()["expires_at"] == shorter
    assert client.get(f"/api/interviews/{interview}/recordings").json()["retention_days"] == 90

    setting(client, mode="memos")
    assert client.post(f"/api/interviews/{interview}/recording-consent",
                       json={"granted": True}).status_code == 409
    assert start(client, interview, "interview", "camera", "video/webm").status_code == 403
    assert start(client, interview).status_code == 201
    setting(client, mode="off")
    assert start(client, interview).status_code == 403
    # What was made stays until it expires.
    assert len(client.get(f"/api/interviews/{interview}/recordings").json()["recordings"]) == 1

    member = f"rc-member-{data['slug']}@example.test"
    add_member(db, data["org"], "interviewer", member, "Member")
    switch_user(client, member)
    assert client.get(SETTING).status_code == 200
    assert client.put(SETTING, json={"mode": "all", "retention_days": 30,
                                     "panel_sharing": True, "ask_in_invites": False}
                      ).status_code == 403


def test_a_recording_shared_with_the_panel_plays_for_them_and_stays_the_authors(http):
    client, db, data = http
    application = apply_as(client, data, "Pia", "pia.rc@example.test")
    interview = book(db, data, application, data["user"], when="-30 minutes")
    colleague = f"rc-panel-{data['slug']}@example.test"
    panelist(db, data, interview, colleague)
    login(client, data)
    base = f"/api/interviews/{interview}/recordings"

    memo = start(client, interview).json()
    upload(client, interview, memo["id"], 0, b"thoughts")
    # Marked while recording, in any order; kept in time order.
    assert client.post(f"{base}/{memo['id']}/markers", json={"at_seconds": 30}).status_code == 200
    marked = client.post(f"{base}/{memo['id']}/markers", json={"at_seconds": 5})
    assert marked.json()["markers"] == [5, 30]

    assert client.put(f"{base}/{memo['id']}/sharing", json={"shared": True}).status_code == 403
    setting(client, panel_sharing=True)
    shared = client.put(f"{base}/{memo['id']}/sharing", json={"shared": True})
    assert shared.status_code == 200 and shared.json()["shared_with_panel"] is True

    switch_user(client, colleague)
    seen = client.get(base).json()["recordings"]
    assert [(r["id"], r["mine"], r["author_name"], r["markers"]) for r in seen] == [
        (memo["id"], False, "Owner", [5, 30])]
    assert client.get(f"{base}/{memo['id']}/media").content == b"thoughts"
    assert client.delete(f"{base}/{memo['id']}").status_code == 404
    assert client.put(f"{base}/{memo['id']}/sharing", json={"shared": False}).status_code == 404
    assert client.post(f"{base}/{memo['id']}/markers", json={"at_seconds": 1}).status_code == 404
    assert upload(client, interview, memo["id"], 1, b"x").status_code == 404

    # Sharing switched off takes every share back.
    switch_user(client, data["email"])
    setting(client, panel_sharing=False)
    switch_user(client, colleague)
    assert client.get(base).json()["recordings"] == []


def test_the_candidate_answers_ahead_in_the_portal(http):
    client, db, data = http
    email = "cora.rc@example.test"
    application = apply_as(client, data, "Cora", email)
    interview = book(db, data, application, data["user"], when="2 days")
    login(client, data)
    base = f"/api/interviews/{interview}/recordings"
    assert client.get(base).json()["request"] is None

    asked = client.post(f"/api/interviews/{interview}/recording-request")
    assert asked.status_code == 200, asked.text
    assert asked.json()["email_status"] == "queued"
    mail = db.execute(
        "select subject, body_text from system_email where to_address=%s"
        " and purpose='recording_consent'", (email,)).fetchone()
    assert mail["subject"].startswith("May we record your interview")
    assert "will not affect your application" in mail["body_text"]
    token = re.search(r"/portal/sign-in#(\S+)", mail["body_text"]).group(1)

    client.post("/api/auth/logout")
    client.cookies.clear()
    portal = client.post("/api/portal/session", json={"token": token})
    assert portal.status_code == 200, portal.text
    question = portal.json()["interviews"][0]["recording"]
    assert question["asked"] is True and question["granted"] is None
    assert question["statement"].startswith("With your permission")
    assert "30 days" in question["statement"]

    agreed = client.post(f"/api/portal/interviews/{interview}/recording-consent",
                         json={"granted": True})
    assert agreed.status_code == 200, agreed.text
    assert agreed.json()["interviews"][0]["recording"]["granted"] is True

    login(client, data)
    listed = client.get(base).json()
    assert listed["consent"]["granted"] is True
    assert listed["consent"]["captured_via"] == "candidate_portal"
    room = start(client, interview, "interview", "camera", "video/webm").json()
    assert upload(client, interview, room["id"], 0, b"room").status_code == 200

    # Changing their mind deletes what was recorded.
    enter_portal(client, db, data, email)
    declined = client.post(f"/api/portal/interviews/{interview}/recording-consent",
                           json={"granted": False})
    assert declined.json()["interviews"][0]["recording"]["granted"] is False
    assert queued(db, room["id"]) == 1
    evidence = db.execute(
        "select captured_via, evidence from consent_record where purpose='interview_recording'"
        " and evidence->>'interview_id'=%s order by occurred_at", (str(interview),)).fetchall()
    assert [r["captured_via"] for r in evidence] == ["candidate_portal", "candidate_portal"]
    assert evidence[0]["evidence"]["statement"] == question["statement"]


def test_invitations_ask_about_recording_when_the_organization_chooses(http):
    client, db, data = http
    login(client, data)
    setting(client, ask_in_invites=True)
    _, interview, _ = scheduled(client, db, data)
    candidate = [r for r in rows(db, interview["id"]) if r["kind"] == "candidate"][0]
    assert "We would like to record this interview, but only if you agree" in candidate["body_text"]
    assert f"/careers/{data['slug']}/portal" in candidate["body_text"]
    interviewer = [r for r in rows(db, interview["id"]) if r["kind"] == "interviewer"][0]
    assert "record this interview" not in interviewer["body_text"]
