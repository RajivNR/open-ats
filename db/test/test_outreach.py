"""Outreach sequences: a few emails to someone who has not applied (migration 0080)."""

from __future__ import annotations

import re

from test_http import add_member, login
from test_http import http as http
from test_requisition_approvals import sign_in_as

STEPS = [
    {
        "wait_days": 0,
        "subject": "{{job_title}} at {{organization}}",
        "body": "Hi {{first_name}}, I'm {{sender_name}}. Would you talk about {{job_title}}?",
    },
    {"wait_days": 3, "subject": "Following up", "body": "Hi {{first_name}}, just checking in."},
]


def run(client):
    from ats.core.outreach import send_outreach_steps

    return client.portal.call(send_outreach_steps)


def sourced(db, data, first, email):
    """Someone found, not applied: a record with an address and nothing else."""
    candidate = db.execute(
        "insert into candidate (org_id, first_name, last_name, created_by)"
        " values (%s,%s,'Sourced',%s) returning id",
        (data["org"], first, data["user"]),
    ).fetchone()["id"]
    db.execute(
        "insert into candidate_email (org_id, candidate_id, email, is_primary)"
        " values (%s,%s,%s,true)",
        (data["org"], candidate, email),
    )
    return str(candidate)


def sequence(client, steps=STEPS, name="Backend outreach"):
    made = client.post("/api/outreach/sequences", json={"name": name, "steps": steps})
    assert made.status_code == 201, made.text
    return made.json()


def emails_to(db, candidate):
    return db.execute(
        "select m.subject, m.body_text, m.from_address, m.status::text as status"
        " from message m join conversation v on v.id = m.conversation_id"
        " where v.candidate_id = %s and m.direction = 'outbound' order by m.created_at",
        (candidate,),
    ).fetchall()


def enrollment(db, candidate):
    return db.execute(
        "select * from outreach_enrollment where candidate_id = %s"
        " order by started_at desc limit 1",
        (candidate,),
    ).fetchone()


def test_a_sequence_sends_each_step_from_its_sender_then_finishes(http):
    client, db, data = http
    login(client, data)
    bad = client.post(
        "/api/outreach/sequences",
        json={"name": "Bad", "steps": [{"subject": "Hi {{firstname}}", "body": "x"}]},
    )
    assert bad.status_code == 422 and "{{firstname}}" in bad.text
    made = sequence(client)
    assert made["names_job"] and [s["wait_days"] for s in made["steps"]] == [0, 3]

    lin = sourced(db, data, "Lin", "lin@example.test")
    no_job = client.post(f"/api/candidates/{lin}/outreach", json={"sequence_id": made["id"]})
    assert no_job.status_code == 422
    started = client.post(
        f"/api/candidates/{lin}/outreach",
        json={"sequence_id": made["id"], "job_id": str(data["job"])},
    )
    assert started.status_code == 201, started.text
    [state] = started.json()["enrollments"]
    assert (state["status"], state["emails_sent"], state["steps"]) == ("active", 0, 2)
    twice = client.post(
        f"/api/candidates/{lin}/outreach",
        json={"sequence_id": made["id"], "job_id": str(data["job"])},
    )
    assert twice.status_code == 409

    run(client)
    [first] = emails_to(db, lin)
    assert first["subject"] == "Engineer at Test" and first["status"] == "queued"
    assert first["from_address"] == data["email"]
    assert first["body_text"].startswith("Hi Lin, I'm Owner. Would you talk about Engineer?")
    assert "Why you are hearing from us" in first["body_text"]
    assert re.search(r"/outreach/stop/\S+", first["body_text"])
    after_first = enrollment(db, lin)
    assert after_first["next_position"] == 1 and after_first["status"] == "active"

    run(client)
    assert len(emails_to(db, lin)) == 1
    db.execute(
        "update outreach_enrollment set next_send_at = now() - interval '1 minute' where id = %s",
        (after_first["id"],),
    )
    run(client)
    second = emails_to(db, lin)[1]
    assert second["subject"] == "Following up"
    assert "Why you are hearing from us" not in second["body_text"]
    assert "Stop these emails" in second["body_text"]
    assert enrollment(db, lin)["status"] == "finished"

    listed = client.get("/api/outreach/enrollments?active_only=false").json()
    assert [(e["candidate_name"], e["status"], e["emails_sent"]) for e in listed] == [
        ("Lin Sourced", "finished", 2)
    ]


def test_a_reply_an_opt_out_or_applying_stops_it(http):
    client, db, data = http
    login(client, data)
    made = sequence(client)
    start = {"sequence_id": made["id"], "job_id": str(data["job"])}

    # A reply stops the next email.
    max_ = sourced(db, data, "Max", "max@example.test")
    client.post(f"/api/candidates/{max_}/outreach", json=start)
    run(client)
    conversation = db.execute(
        "select id from conversation where candidate_id = %s", (max_,)
    ).fetchone()["id"]
    db.execute(
        "insert into message (org_id, conversation_id, direction, status, from_address,"
        " to_addresses, subject, body_text) values (%s,%s,'inbound','received',"
        " 'max@example.test', array['owner@example.test'], 'Re: hello', 'Sounds good')",
        (data["org"], conversation),
    )
    db.execute(
        "update outreach_enrollment set next_send_at = now() where candidate_id = %s", (max_,)
    )
    run(client)
    assert (enrollment(db, max_)["status"], enrollment(db, max_)["stop_reason"]) == (
        "stopped",
        "replied",
    )
    assert len(emails_to(db, max_)) == 1

    # The person stops it from the link, and cannot be started again.
    noa = sourced(db, data, "Noa", "noa@example.test")
    client.post(f"/api/candidates/{noa}/outreach", json=start)
    run(client)
    token = re.search(r"/outreach/stop/(\S+)", emails_to(db, noa)[0]["body_text"]).group(1)
    client.post("/api/auth/logout")
    client.cookies.clear()
    page = client.get(f"/api/outreach/stop/{token}").json()
    assert (page["organization"], page["stopped"]) == ("Test", False)
    # In the organization's own careers look, not openATS's (0087).
    assert (page["brand"]["name"], page["brand"]["slug"]) == ("Test", data["slug"])
    assert client.post(f"/api/outreach/stop/{token}").json()["stopped"] is True
    assert client.get("/api/outreach/stop/not-a-token").status_code == 404
    login(client, data)
    assert enrollment(db, noa)["stop_reason"] == "opted_out"
    consent = db.execute(
        "select granted, captured_via from consent_record where candidate_id = %s"
        " and purpose = 'marketing'",
        (noa,),
    ).fetchone()
    assert (consent["granted"], consent["captured_via"]) == (False, "outreach_stop_link")
    again = client.post(f"/api/candidates/{noa}/outreach", json=start)
    assert again.status_code == 422 and "asked not to be contacted" in again.text
    assert client.get(f"/api/candidates/{noa}/outreach").json()["blocked"] == (
        "This person asked not to be contacted about roles."
    )

    # Applying stops it too.
    ora = sourced(db, data, "Ora", "ora@example.test")
    client.post(f"/api/candidates/{ora}/outreach", json=start)
    db.execute(
        "insert into application (org_id, candidate_id, job_id) values (%s,%s,%s)",
        (data["org"], ora, data["job"]),
    )
    run(client)
    assert enrollment(db, ora)["stop_reason"] == "applied" and emails_to(db, ora) == []

    # And the team can stop it.
    pia = sourced(db, data, "Pia", "pia@example.test")
    state = client.post(f"/api/candidates/{pia}/outreach", json=start).json()
    stopped = client.post(f"/api/outreach/enrollments/{state['enrollments'][0]['id']}/stop")
    assert stopped.status_code == 200 and stopped.json()["stop_reason"] == "stopped_by_team"


def test_who_runs_outreach_and_what_is_kept(http):
    client, db, data = http
    login(client, data)
    made = sequence(client, steps=[{"subject": "Hello {{first_name}}", "body": "A quick note."}])
    quinn = sourced(db, data, "Quinn", "quinn@example.test")
    for role in ("interviewer", "recruiter"):
        email = f"{role}-outreach-{data['slug']}@example.test"
        add_member(db, data["org"], role, email)
        sign_in_as(client, email)
        listed = client.get("/api/outreach/sequences")
        assert listed.status_code == (200 if role == "recruiter" else 403)
        # A recruiter who cannot see Quinn cannot reach them.
        reach = client.post(f"/api/candidates/{quinn}/outreach", json={"sequence_id": made["id"]})
        assert reach.status_code in (403, 404)

    login(client, data)
    client.post(f"/api/candidates/{quinn}/outreach", json={"sequence_id": made["id"]})
    run(client)
    assert client.delete(f"/api/outreach/sequences/{made['id']}").status_code == 409
    off = client.put(
        f"/api/outreach/sequences/{made['id']}",
        json={
            "name": made["name"],
            "is_active": False,
            "steps": [{"subject": "Hello", "body": "Hi"}],
        },
    )
    assert off.status_code == 200 and off.json()["is_active"] is False
    rae = sourced(db, data, "Rae", "rae@example.test")
    refused = client.post(f"/api/candidates/{rae}/outreach", json={"sequence_id": made["id"]})
    assert refused.status_code == 422 and "switched off" in refused.text
    spare = sequence(client, steps=[{"subject": "Hi", "body": "Hello"}], name="Spare")
    assert client.delete(f"/api/outreach/sequences/{spare['id']}").status_code == 204

    with db.transaction():
        db.execute(
            "select set_config('ats.org_id', %s, true), set_config('ats.user_id', %s, true)",
            (str(data["org"]), str(data["user"])),
        )
        exported = db.execute("select candidate_export(%s) as data", (quinn,)).fetchone()["data"]
    assert [(o["sequence"], o["emails_sent"]) for o in exported["outreach"]] == [
        ("Backend outreach", 1)
    ]
    request = client.post(
        "/api/privacy/requests", json={"subject_email": "quinn@example.test", "kind": "erasure"}
    ).json()
    base = f"/api/privacy/requests/{request['id']}"
    client.patch(base, json={"candidate_id": quinn, "status": "in_progress"})
    assert (
        client.post(base + "/erase", json={"confirm_email": "quinn@example.test"}).status_code
        == 200
    )
    assert (
        db.execute(
            "select count(*) as n from outreach_enrollment where candidate_id = %s", (quinn,)
        ).fetchone()["n"]
        == 0
    )


def test_someone_already_in_process_or_hired_is_not_sourced(http):
    """Outreach is for people who have not applied; it says so when it refuses."""
    client, db, data = http
    login(client, data)
    made = sequence(client)
    start = {"sequence_id": made["id"], "job_id": str(data["job"])}
    rae = sourced(db, data, "Rae", "rae@example.test")
    db.execute(
        "insert into application (org_id, candidate_id, job_id) values (%s,%s,%s)",
        (data["org"], rae, data["job"]),
    )
    refused = client.post(f"/api/candidates/{rae}/outreach", json=start)
    assert refused.status_code == 409
    assert refused.json()["detail"] == "They are already in the hiring process for Engineer."

    # The decision log is the only way to hire; set the projection directly for this check.
    with db.transaction():
        db.execute("set local session_replication_role = replica")
        db.execute("update application set status = 'hired' where candidate_id = %s", (rae,))
    refused = client.post(f"/api/candidates/{rae}/outreach", json=start)
    assert refused.status_code == 409 and refused.json()["detail"] == "They were hired as Engineer."
