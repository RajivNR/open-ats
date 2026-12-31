"""Job alerts and the talent community on the careers site (0096)."""

from __future__ import annotations

import re
import uuid

from test_http import add_member, login, switch_user
from test_http import http as http

from ats.core.job_alerts import digest, send_job_alerts, tidy_job_alerts


def sign_up(client, data, email, **fields):
    return client.post(f"/api/careers/{data['slug']}/alerts", json={"email": email, **fields})


def emailed_token(db, email, purpose="job_alert_confirm"):
    row = db.execute(
        "select body_text from system_email where to_address = %s and purpose = %s"
        " order by created_at desc limit 1",
        (email, purpose),
    ).fetchone()
    if row is None:
        return None
    return re.search(r"/alerts(?:/confirm)?#(\S+)", row["body_text"]).group(1)


def confirm(client, data, token):
    return client.post(f"/api/careers/{data['slug']}/alerts/confirm", json={"token": token})


def publish(
    db,
    data,
    title,
    body="Build things",
    *,
    department=None,
    place=None,
    remote=False,
    confidential=False,
):
    """A job on the careers site, published now."""
    job = db.execute(
        "insert into job(org_id,reference,title,status,created_by,department_id,is_remote,"
        " is_confidential) values(%s,%s,%s,'open',%s,%s,%s,%s) returning id",
        (
            data["org"],
            "J" + uuid.uuid4().hex[:6],
            title,
            data["user"],
            department,
            remote,
            confidential,
        ),
    ).fetchone()["id"]
    if place:
        location = db.execute(
            "insert into location(org_id,name,city,country_code) values(%s,%s,%s,'GB')"
            " on conflict (org_id, name) do update set city = excluded.city returning id",
            (data["org"], place, place),
        ).fetchone()["id"]
        db.execute(
            "insert into job_location(org_id,job_id,location_id) values(%s,%s,%s)",
            (data["org"], job, location),
        )
    db.execute(
        "insert into job_posting(org_id,job_id,channel_id,title,body_md,status,published_at)"
        " select %s,%s,id,%s,%s,'published',now() from posting_channel"
        " where org_id=%s and kind='careers_site'",
        (data["org"], job, title, body, data["org"]),
    )
    return job


def alerts_to(db, data, email):
    return db.execute(
        "select subject, body_text from system_email where org_id = %s and to_address = %s"
        " and purpose = 'job_alert' order by created_at",
        (data["org"], email),
    ).fetchall()


def test_an_alert_waits_for_confirmation_then_sends_new_matching_jobs_once(http):
    client, db, data = http
    options = client.get(f"/api/careers/{data['slug']}/alerts").json()
    assert options["enabled"] is True

    answer = sign_up(
        client, data, "Grace@Example.test", name="Grace Hopper", keywords="compiler, rust"
    )
    assert answer.status_code == 202, answer.text
    assert "Nothing is sent until you do" in answer.json()["message"]
    token = emailed_token(db, "grace@example.test")
    assert token
    # Before confirming, the link is a confirmation and nothing else.
    assert (
        client.post(f"/api/careers/{data['slug']}/alerts/manage", json={"token": token}).status_code
        == 404
    )
    publish(db, data, "Compiler Engineer")
    client.portal.call(send_job_alerts)
    assert alerts_to(db, data, "grace@example.test") == []

    confirmed = confirm(client, data, token)
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json() == {"confirmed": True, "community": False}
    # Jobs already up when they confirmed are not news.
    client.portal.call(send_job_alerts)
    assert alerts_to(db, data, "grace@example.test") == []

    wanted = publish(db, data, "Rust Developer")
    publish(db, data, "Office Manager", "Run the office")
    publish(db, data, "Secret Rust Team", confidential=True)
    client.portal.call(send_job_alerts)
    [sent] = alerts_to(db, data, "grace@example.test")
    assert sent["subject"] == "New at Test: Rust Developer"
    assert f"/careers/{data['slug']}/jobs/{wanted}" in sent["body_text"]
    assert "Office Manager" not in sent["body_text"] and "Secret" not in sent["body_text"]
    assert sent["body_text"].startswith("Hello Grace,")

    # Told once; and at most one email a day even when more jobs come.
    publish(db, data, "Senior Rust Developer")
    client.portal.call(send_job_alerts)
    assert len(alerts_to(db, data, "grace@example.test")) == 1
    db.execute(
        "update job_alert set last_sent_at = now() - interval '1 day'"
        " where email = 'grace@example.test' and org_id = %s",
        (data["org"],),
    )
    client.portal.call(send_job_alerts)
    later = alerts_to(db, data, "grace@example.test")
    assert len(later) == 2 and "Senior Rust Developer" in later[1]["body_text"]
    assert "Rust Developer\n" not in later[1]["body_text"].replace("Senior Rust Developer", "")


def test_each_alert_email_opens_the_alert_to_change_or_stop(http):
    client, db, data = http
    sign_up(client, data, "lin@example.test", keywords="designer")
    confirm(client, data, emailed_token(db, "lin@example.test"))
    publish(db, data, "Product Designer")
    client.portal.call(send_job_alerts)
    manage = emailed_token(db, "lin@example.test", "job_alert")
    url = f"/api/careers/{data['slug']}/alerts/manage"

    seen = client.post(url, json={"token": manage}).json()
    assert seen["email"] == "lin@example.test" and seen["keywords"] == "designer"
    changed = client.put(url, json={"token": manage, "keywords": "illustrator", "place": "Leeds"})
    assert changed.status_code == 200, changed.text
    assert changed.json()["keywords"] == "illustrator" and changed.json()["place"] == "Leeds"

    stopped = client.post(f"/api/careers/{data['slug']}/alerts/stop", json={"token": manage})
    assert stopped.status_code == 204
    assert db.execute("select 1 from job_alert where email = 'lin@example.test'").fetchone() is None
    assert client.post(url, json={"token": manage}).status_code == 404
    # Stopping twice is fine.
    assert (
        client.post(f"/api/careers/{data['slug']}/alerts/stop", json={"token": manage}).status_code
        == 204
    )


def test_signing_up_someone_elses_address_changes_nothing_until_they_agree(http):
    client, db, data = http
    sign_up(client, data, "ken@example.test", keywords="python")
    first = emailed_token(db, "ken@example.test")
    confirm(client, data, first)

    sign_up(client, data, "ken@example.test", keywords="sales", join_community=True)
    second = emailed_token(db, "ken@example.test")
    assert second != first
    row = db.execute(
        "select keywords, join_community, confirmed_at from job_alert"
        " where email = 'ken@example.test'"
    ).fetchone()
    assert row["keywords"] == "python" and not row["join_community"]
    assert row["confirmed_at"] is not None

    assert confirm(client, data, second).status_code == 200
    row = db.execute(
        "select keywords, join_community from job_alert where email = 'ken@example.test'"
    ).fetchone()
    assert row["keywords"] == "sales" and row["join_community"]
    # A link already used to confirm cannot confirm again, but still opens the alert.
    assert (
        client.post(
            f"/api/careers/{data['slug']}/alerts/manage", json={"token": second}
        ).status_code
        == 200
    )


def test_matching_by_department_and_place_with_remote_jobs_anywhere(http):
    client, db, data = http
    # Both are departments a workspace starts with (0147).
    engineering = db.execute(
        "select id from department where org_id = %s and name = 'Engineering'",
        (data["org"],),
    ).fetchone()["id"]
    names = [
        d["name"] for d in client.get(f"/api/careers/{data['slug']}/alerts").json()["departments"]
    ]
    assert "Engineering" in names and "Sales" in names
    assert names == sorted(names), "the sign-up offers them in name order"
    sign_up(client, data, "ines@example.test", department_id=str(engineering), place="leeds")
    confirm(client, data, emailed_token(db, "ines@example.test"))

    publish(db, data, "Backend Engineer", department=engineering, place="Leeds")
    publish(db, data, "Frontend Engineer", department=engineering, place="London")
    publish(db, data, "Platform Engineer", department=engineering, remote=True)
    publish(db, data, "Account Executive", place="Leeds")
    client.portal.call(send_job_alerts)
    [sent] = alerts_to(db, data, "ines@example.test")
    assert sent["subject"] == "2 new jobs at Test"
    assert "Backend Engineer (Leeds)" in sent["body_text"]
    assert "Platform Engineer (remote)" in sent["body_text"]
    assert "Frontend" not in sent["body_text"] and "Account" not in sent["body_text"]


def test_an_alert_on_a_department_covers_the_departments_inside_it(http):
    """A department includes what sits inside it (0148).

    Someone who asks to hear about Engineering roles and is sent nothing when
    "Platform Engineer" opens under Engineering → Platform has been told a
    falsehood by omission, and has no way to find out: the alert says
    Engineering, and Platform is in Engineering.
    """
    client, db, data = http
    engineering = db.execute(
        "select id from department where org_id = %s and name = 'Engineering'",
        (data["org"],),
    ).fetchone()["id"]
    platform = db.execute(
        "insert into department(org_id,name,parent_id) values(%s,'Platform',%s) returning id",
        (data["org"], engineering),
    ).fetchone()["id"]
    databases = db.execute(
        "insert into department(org_id,name,parent_id) values(%s,'Databases',%s) returning id",
        (data["org"], platform),
    ).fetchone()["id"]
    sales = db.execute(
        "select id from department where org_id = %s and name = 'Sales'", (data["org"],)
    ).fetchone()["id"]

    sign_up(client, data, "nadia@example.test", department_id=str(engineering))
    confirm(client, data, emailed_token(db, "nadia@example.test"))

    publish(db, data, "Engineering Manager", department=engineering)
    publish(db, data, "Platform Engineer", department=platform)
    # Two levels down, because the walk is recursive and not one hop.
    publish(db, data, "Database Engineer", department=databases)
    publish(db, data, "Account Executive", department=sales)
    publish(db, data, "Office Manager")

    client.portal.call(send_job_alerts)
    [sent] = alerts_to(db, data, "nadia@example.test")
    assert sent["subject"] == "3 new jobs at Test"
    for title in ("Engineering Manager", "Platform Engineer", "Database Engineer"):
        assert title in sent["body_text"]
    # Not a sibling department, and not a job filed under nothing.
    assert "Account Executive" not in sent["body_text"]
    assert "Office Manager" not in sent["body_text"]


def test_the_sign_up_form_is_told_which_departments_sit_inside_others(http):
    client, db, data = http
    engineering = db.execute(
        "select id from department where org_id = %s and name = 'Engineering'",
        (data["org"],),
    ).fetchone()["id"]
    db.execute(
        "insert into department(org_id,name,parent_id) values(%s,'Platform',%s)",
        (data["org"], engineering),
    )
    offered = {
        row["name"]: row
        for row in client.get(f"/api/careers/{data['slug']}/alerts").json()["departments"]
    }
    # So the form can draw the tree, and say that choosing one includes it.
    assert offered["Platform"]["parent_id"] == str(engineering)
    assert offered["Engineering"]["parent_id"] is None


def test_joining_the_community_keeps_them_on_file_in_the_chosen_pool(http):
    client, db, data = http
    login(client, data)
    pool = client.post("/api/talent-pools", json={"name": "Talent community"})
    assert pool.status_code in (200, 201), pool.text
    pool_id = pool.json()["id"]
    saved = client.put(
        "/api/settings/job-alerts", json={"enabled": True, "community_pool_id": pool_id}
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["community_pool_name"] == "Talent community"

    sign_up(client, data, "mary@example.test", name="Mary Jackson", join_community=True)
    assert (
        "talent community"
        in db.execute(
            "select body_text from system_email where to_address = 'mary@example.test'"
        ).fetchone()["body_text"]
    )
    # Nobody is on file before confirming.
    assert (
        db.execute(
            "select 1 from candidate_email where email = 'mary@example.test' and org_id = %s",
            (data["org"],),
        ).fetchone()
        is None
    )
    done = confirm(client, data, emailed_token(db, "mary@example.test"))
    assert done.json() == {"confirmed": True, "community": True}

    person = db.execute(
        "select c.id, c.first_name, c.last_name from candidate c"
        " join candidate_email e on e.candidate_id = c.id"
        " where e.email = 'mary@example.test' and c.org_id = %s",
        (data["org"],),
    ).fetchone()
    assert (person["first_name"], person["last_name"]) == ("Mary", "Jackson")
    consent = db.execute(
        "select granted, captured_via from consent_record where candidate_id = %s"
        " and purpose = 'talent_pool'",
        (person["id"],),
    ).fetchone()
    assert consent["granted"] and consent["captured_via"] == "careers_site"
    member = db.execute(
        "select note from talent_pool_member where pool_id = %s and candidate_id = %s",
        (pool_id, person["id"]),
    ).fetchone()
    assert member["note"] == "Joined the talent community on the careers site"

    settings = client.get("/api/settings/job-alerts").json()
    assert (settings["confirmed"], settings["community"]) == (1, 1)
    [listed] = client.get("/api/settings/job-alerts", params={"q": "mary"}).json()["people"]
    assert listed["candidate_id"] == str(person["id"])

    # Erasing the candidate stops the alert with them.
    db.execute("update candidate set redacted_at = now() where id = %s", (person["id"],))
    assert (
        db.execute("select 1 from job_alert where email = 'mary@example.test'").fetchone() is None
    )


def test_only_administrators_see_and_remove_the_people_signed_up(http):
    client, db, data = http
    sign_up(client, data, "sam@example.test")
    add_member(db, data["org"], "recruiter", f"rec-{data['slug']}@example.test")
    switch_user(client, f"rec-{data['slug']}@example.test")
    assert client.get("/api/settings/job-alerts").status_code == 403
    switch_user(client, data["email"])
    [person] = client.get("/api/settings/job-alerts").json()["people"]
    assert person["confirmed_at"] is None
    assert client.delete(f"/api/settings/job-alerts/people/{person['id']}").status_code == 204
    assert client.get("/api/settings/job-alerts").json()["people"] == []
    assert client.delete(f"/api/settings/job-alerts/people/{person['id']}").status_code == 404


def test_switched_off_alerts_refuse_sign_ups(http):
    client, db, data = http
    login(client, data)
    client.put("/api/settings/job-alerts", json={"enabled": False})
    assert client.get(f"/api/careers/{data['slug']}/alerts").json()["enabled"] is False
    assert sign_up(client, data, "zoe@example.test").status_code == 404


def test_unconfirmed_sign_ups_are_forgotten_after_a_week(http):
    client, db, data = http
    sign_up(client, data, "old@example.test")
    sign_up(client, data, "new@example.test")
    db.execute(
        "update job_alert set created_at = now() - interval '8 days'"
        " where email = 'old@example.test'"
    )
    client.portal.call(tidy_job_alerts)
    left = {
        r["email"]
        for r in db.execute(
            "select email::text from job_alert where org_id = %s", (data["org"],)
        ).fetchall()
    }
    assert left == {"new@example.test"}


def test_the_digest_reads_naturally():
    jobs = [
        {"job_title": "Nurse", "job_id": "j1", "places": "Leeds, York", "is_remote": False},
        {"job_title": "Medic", "job_id": "j2", "places": None, "is_remote": True},
    ]
    subject, body = digest(None, "Acme", jobs, "https://x.test", "acme", "https://x.test/m")
    assert subject == "2 new jobs at Acme"
    assert body.startswith("Hello there,\n\nNew jobs match")
    assert "- Nurse (Leeds, York)\n  https://x.test/careers/acme/jobs/j1" in body
    assert "- Medic (remote)" in body and "stop these emails: https://x.test/m" in body
