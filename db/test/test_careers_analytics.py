"""Counting how visitors move through the careers site, without knowing who they are (0096)."""

from __future__ import annotations

import uuid

from test_http import add_member, login, switch_user
from test_http import http as http
from test_job_alerts import publish

from ats.core.attribution import Arrival, source_of


def step(client, data, event, job=None, **arrival):
    response = client.post(
        f"/api/careers/{data['slug']}/events",
        json={"event": event, "job_id": str(job) if job else None, "arrival": arrival or None},
    )
    assert response.status_code == 204, response.text
    assert "set-cookie" not in response.headers
    return response


def apply_from(client, data, email, **arrival):
    response = client.post(
        f"/api/careers/{data['slug']}/jobs/{data['job']}/apply",
        json={
            "first_name": "Ada",
            "last_name": "Lovelace",
            "email": email,
            "consent_to_processing": True,
            "arrival": arrival or None,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["application_id"]


def test_sources_are_named_plainly():
    assert source_of(None) == "direct"
    assert source_of(Arrival(link="AbCdEfGh12")) == "link:abcdefgh12"
    assert source_of(Arrival(utm_source="LinkedIn")) == "linkedin"
    assert source_of(Arrival(referrer_host="uk.indeed.com")) == "indeed"
    assert source_of(Arrival(utm_source="Newsletter")) == "newsletter"
    assert source_of(Arrival(referrer_host="www.example.org")) == "example.org"


def test_the_funnel_follows_visitors_from_the_list_to_applying(http):
    client, db, data = http
    for _ in range(3):
        step(client, data, "list_view")
    step(client, data, "job_view", data["job"], utm_source="linkedin")
    step(client, data, "job_view", data["job"])
    step(client, data, "apply_start", data["job"], utm_source="linkedin")
    step(client, data, "step_questions", data["job"], utm_source="linkedin")
    step(client, data, "step_send", data["job"], utm_source="linkedin")
    apply_from(client, data, "ada@example.test", utm_source="linkedin")
    apply_from(client, data, "bo@example.test")

    login(client, data)
    report = client.get("/api/careers-site/analytics", params={"days": 30})
    assert report.status_code == 200, report.text
    found = report.json()
    funnel = {s["event"]: s["count"] for s in found["funnel"]}
    assert funnel == {
        "list_view": 3,
        "job_view": 2,
        "apply_start": 1,
        "step_questions": 1,
        "step_send": 1,
        "submitted": 2,
    }
    sources = {s["source"]: s for s in found["sources"]}
    assert sources["linkedin"]["label"] == "LinkedIn"
    assert (sources["linkedin"]["job_views"], sources["linkedin"]["applications"]) == (1, 1)
    assert sources["direct"]["label"] == "Direct or unknown"
    assert sources["direct"]["applications"] == 1
    [job] = found["jobs"]
    assert job["title"] == "Engineer" and (job["job_views"], job["applications"]) == (2, 2)
    assert found["days"][-1]["visits"] == 5 and found["days"][-1]["applications"] == 2
    # Nothing about any one person is kept.
    stored = db.execute("select * from careers_metric where org_id = %s", (data["org"],)).fetchall()
    assert set(stored[0]) == {"org_id", "day", "job_id", "source", "event", "count"}


def test_a_tracking_link_is_reported_by_its_label(http):
    client, db, data = http
    login(client, data)
    source = db.execute(
        "select id from candidate_source where org_id = %s limit 1", (data["org"],)
    ).fetchone()["id"]
    code = uuid.uuid4().hex[:10]
    db.execute(
        "insert into tracking_link (org_id, job_id, code, label, source_id)"
        " values (%s, %s, %s, 'Spring poster', %s)",
        (data["org"], data["job"], code, source),
    )
    step(client, data, "job_view", data["job"], link=code)
    apply_from(client, data, "cy@example.test", link=code)
    sources = client.get("/api/careers-site/analytics").json()["sources"]
    [row] = [s for s in sources if s["source"] == f"link:{code}"]
    assert row["label"] == "Spring poster (tracking link)" and row["applications"] == 1


def test_steps_for_hidden_jobs_count_only_as_the_site(http):
    client, db, data = http
    secret = publish(db, data, "Secret role", confidential=True)
    step(client, data, "job_view", secret)
    step(client, data, "job_view", uuid.uuid4())
    rows = db.execute(
        "select job_id, count from careers_metric where org_id = %s", (data["org"],)
    ).fetchall()
    assert [(r["job_id"], r["count"]) for r in rows] == [(None, 2)]
    # Applying is counted by the application, never by the page.
    refused = client.post(f"/api/careers/{data['slug']}/events", json={"event": "submitted"})
    assert refused.status_code == 422


def test_the_report_is_for_recruiters_and_administrators(http):
    client, db, data = http
    add_member(db, data["org"], "interviewer", f"int-{data['slug']}@example.test")
    switch_user(client, f"int-{data['slug']}@example.test")
    assert client.get("/api/careers-site/analytics").status_code == 403
    add_member(db, data["org"], "recruiter", f"rec-{data['slug']}@example.test")
    switch_user(client, f"rec-{data['slug']}@example.test")
    assert client.get("/api/careers-site/analytics").status_code == 200
