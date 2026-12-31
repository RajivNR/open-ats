"""The analytics dashboard: one slice of the period, numbers that agree, scoped by access."""

from __future__ import annotations

from test_http import PASSWORD, add_member, login
from test_http import http as http


def apply_as(client, data, first, email):
    response = client.post(
        f"/api/careers/{data['slug']}/jobs/{data['job']}/apply",
        json={
            "first_name": first,
            "last_name": "Tester",
            "email": email,
            "consent_to_processing": True,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["application_id"]


def test_the_dashboard_counts_one_period_consistently(http):
    client, db, data = http
    hired = apply_as(client, data, "Hana", "hana.analytics@example.test")
    rejected = apply_as(client, data, "Rafe", "rafe.analytics@example.test")
    apply_as(client, data, "Aoife", "aoife.analytics@example.test")
    login(client, data)

    hired_stage = db.execute(
        "select id from job_stage where job_id=%s and kind='hired'", (data["job"],)
    ).fetchone()["id"]
    assert (
        client.post(
            f"/api/applications/{hired}/advance", json={"to_stage_id": str(hired_stage)}
        ).status_code
        == 200
    )
    reason = db.execute(
        "select id, label from reason_code where org_id=%s and code='skills_gap'", (data["org"],)
    ).fetchone()
    assert (
        client.post(
            f"/api/applications/{rejected}/reject", json={"reason_code_id": str(reason["id"])}
        ).status_code
        == 200
    )

    for status in ("scheduled", "cancelled"):
        db.execute(
            "insert into interview (org_id, application_id, kind, title, status,"
            " scheduled_start, scheduled_end)"
            " values (%s,%s,'technical','Technical',%s, now(), now() + interval '1h')",
            (data["org"], hired, status),
        )

    response = client.get("/api/analytics?days=30")
    assert response.status_code == 200, response.text
    body = response.json()
    headline = body["headline"]
    assert headline["applications"] == 3
    assert headline["applications_previous"] == 0
    assert headline["hires"] == 1
    assert headline["active"] == 1
    assert headline["open_jobs"] == 1
    assert headline["median_days_to_hire"] is not None
    assert headline["offer_acceptance_pct"] is None and headline["offers_decided"] == 0

    # The weekly series adds up to the headline numbers.
    assert sum(week["applications"] for week in body["weekly"]) == 3
    assert sum(week["hires"] for week in body["weekly"]) == 1
    assert sum(week["rejections"] for week in body["weekly"]) == 1
    assert sum(week["interviews"] for week in body["weekly"]) == 1

    funnel = {step["kind"]: step["reached"] for step in body["funnel"]}
    assert funnel["applied"] == 3 and funnel["hired"] == 1
    assert [step["kind"] for step in body["funnel"]][0] == "applied"
    assert [(s["kind"], s["applications"]) for s in body["stages_now"]] == [("applied", 1)]
    # The hire went straight to the hired stage, which is past interview.
    assert body["sources"] == [
        {"source": "Careers site", "applications": 3, "interviewed": 1, "hires": 1, "rejected": 1}
    ]
    assert body["campaigns"] == []
    assert body["rejections"] == [{"reason": reason["label"], "count": 1}]
    [job] = body["jobs"]
    assert (job["active"], job["new_applications"], job["hires"]) == (1, 3, 1)

    # A job filter narrows everything; a job with no applications shows none.
    other = db.execute(
        "insert into job(org_id,reference,title,status,created_by)"
        " values(%s,'OTHER','Designer','open',%s) returning id",
        (data["org"], data["user"]),
    ).fetchone()["id"]
    narrowed = client.get(f"/api/analytics?days=30&job_id={other}").json()
    assert narrowed["headline"]["applications"] == 0
    assert [j["title"] for j in narrowed["jobs"]] == ["Designer"]

    assert client.get("/api/analytics?days=3").status_code == 422
    assert client.get("/api/analytics?days=1000").status_code == 422


def test_people_only_see_analytics_for_jobs_they_can_access(http):
    client, db, data = http
    apply_as(client, data, "Nia", "nia.analytics@example.test")
    add_member(db, data["org"], "hiring_manager", "harper.analytics@example.test")
    client.post(
        "/api/auth/login",
        json={"email": "harper.analytics@example.test", "password": PASSWORD},
    )
    body = client.get("/api/analytics").json()
    assert body["headline"]["applications"] == 0
    assert body["sources"] == []


def test_a_repeat_visit_reuses_the_report_without_a_read_slot(http, monkeypatch):
    from ats.api import capacity
    from ats.api.routers import analytics

    client, _, data = http
    apply_as(client, data, "Cato", "cato.analytics@example.test")
    login(client, data)
    first = client.get("/api/analytics?days=30").json()
    assert len(analytics.reports) == 1

    def no_slot(*args, **kwargs):
        raise AssertionError("a cached report must not queue for a read slot")

    monkeypatch.setattr(analytics, "admitted_read", no_slot)
    apply_as(client, data, "Dara", "dara.analytics@example.test")
    again = client.get("/api/analytics?days=30").json()
    assert again["headline"]["applications"] == first["headline"]["applications"]
    assert capacity.slots.active == 0


def test_the_report_cache_is_per_person_and_period(http):
    from ats.api.routers import analytics

    client, db, data = http
    apply_as(client, data, "Esme", "esme.analytics@example.test")
    login(client, data)
    everything = client.get("/api/analytics?days=30").json()
    assert everything["headline"]["applications"] >= 1
    # Another period is its own question.
    client.get("/api/analytics?days=60")
    assert len(analytics.reports) == 2

    # Someone with narrower access is never handed the recruiter's answer.
    add_member(db, data["org"], "hiring_manager", "hollis.analytics@example.test")
    client.post(
        "/api/auth/login",
        json={"email": "hollis.analytics@example.test", "password": PASSWORD},
    )
    narrow = client.get("/api/analytics?days=30").json()
    assert narrow["headline"]["applications"] == 0


def test_the_report_cache_can_be_turned_off(http, monkeypatch):
    from ats.api.routers import analytics
    from ats.config import settings

    monkeypatch.setattr(settings(), "analytics_cache_seconds", 0)
    client, _, data = http
    apply_as(client, data, "Fern", "fern.analytics@example.test")
    login(client, data)
    before = client.get("/api/analytics?days=30").json()["headline"]["applications"]
    apply_as(client, data, "Gale", "gale.analytics@example.test")
    after = client.get("/api/analytics?days=30").json()["headline"]["applications"]
    assert after == before + 1
    assert len(analytics.reports) == 0
