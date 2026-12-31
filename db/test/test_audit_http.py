"""Reading the audit log: administrators only, filtered, named, and paged newest first."""

from __future__ import annotations

from test_http import PASSWORD, add_member, apply, login
from test_http import http as http


def test_administrators_read_who_changed_what(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    # Two moves, so there are two entries to page through.
    stages = db.execute(
        "select id from job_stage where job_id=%s order by position offset 1 limit 2",
        (data["job"],),
    ).fetchall()
    for stage in stages:
        moved = client.post(
            f"/api/applications/{application}/advance", json={"to_stage_id": str(stage["id"])}
        )
        assert moved.status_code == 200, moved.text

    page = client.get("/api/audit-log").json()
    assert page["entries"], "the advance should have been audited"
    newest = page["entries"][0]
    assert newest["occurred_at"] >= page["entries"][-1]["occurred_at"]

    changed = client.get("/api/audit-log?entity_type=application").json()["entries"]
    assert changed and all(entry["entity_type"] == "application" for entry in changed)
    entry = next(e for e in changed if e["entity_id"] == application)
    assert entry["entity_label"] == "Application"
    assert entry["subject"] == "Ada Lovelace · Engineer"
    assert entry["link"].startswith("/candidates/")

    facets = client.get("/api/audit-log/facets").json()
    assert {"value": "application", "label": "Application"} in facets["entity_types"]
    assert "update" in facets["actions"]

    # Paging: each page picks up where the last one stopped, with no repeats.
    first = client.get("/api/audit-log?limit=1").json()
    assert len(first["entries"]) == 1 and first["next_id"]
    second = client.get(
        "/api/audit-log",
        params={"limit": 1, "before_time": first["next_time"], "before_id": first["next_id"]},
    ).json()
    assert second["entries"][0]["id"] != first["entries"][0]["id"]
    assert second["entries"][0]["occurred_at"] <= first["entries"][0]["occurred_at"]

    # A future start date finds nothing; a reversed range is refused.
    assert client.get("/api/audit-log?since=2999-01-01").json()["entries"] == []
    reversed_range = client.get("/api/audit-log?since=2026-02-01&until=2026-01-01")
    assert reversed_range.status_code == 422
    assert client.get(f"/api/audit-log?before_id={application}").status_code == 422


def test_only_administrators_read_the_log(http):
    client, db, data = http
    add_member(db, data["org"], "recruiter", "rhea.audit@example.test")
    client.post(
        "/api/auth/login", json={"email": "rhea.audit@example.test", "password": PASSWORD}
    )
    assert client.get("/api/audit-log").status_code == 403
    assert client.get("/api/audit-log/facets").status_code == 403
