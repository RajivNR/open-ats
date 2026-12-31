"""The overview's waiting count opens the same people, under current permissions."""

import uuid

from test_http import http as http
from test_http import login


def applicant(client, db, data, name, days):
    # Historical fixtures must use the decision log, just like normal intake;
    # stage projections deliberately reject direct updates.
    candidate = db.execute(
        "insert into candidate(org_id,first_name,last_name) values(%s,%s,'Waiting') returning id",
        (data["org"], name),
    ).fetchone()["id"]
    application = db.execute(
        "insert into application(org_id,candidate_id,job_id,applied_at)"
        " values(%s,%s,%s,now()-make_interval(days=>%s)) returning id",
        (data["org"], candidate, data["job"], days),
    ).fetchone()["id"]
    stage = db.execute(
        "select id from job_stage where job_id=%s and kind='applied' limit 1", (data["job"],)
    ).fetchone()["id"]
    db.execute(
        "insert into decision(org_id,application_id,decision_type,to_stage_id,actor_kind,"
        "actor_user_id,occurred_at) values(%s,%s,'apply',%s,'user',%s,"
        "now()-make_interval(days=>%s))",
        (data["org"], application, stage, data["user"], days),
    )
    return str(application)


def test_waiting_report_matches_overview_and_pages_and_exports_the_same_candidates(http):
    client, db, data = http
    older = applicant(client, db, data, "Older", 20)
    recent = applicant(client, db, data, "Recent", 1)
    old = applicant(client, db, data, "Old", 10)
    closed = applicant(client, db, data, "Closed", 30)
    login(client, data)
    reason = db.execute(
        "select id from reason_code where org_id=%s and category='rejection'"
        " and not requires_note limit 1",
        (data["org"],),
    ).fetchone()["id"]
    assert (
        client.post(
            f"/api/applications/{closed}/reject", json={"reason_code_id": str(reason)}
        ).status_code
        == 200
    )
    result = client.get("/api/reports/waiting", params={"limit": 1})
    assert result.status_code == 200, result.text
    first = result.json()
    assert first["total"] == client.get("/api/overview").json()["waiting_total"] == 2
    assert len(first["rows"]) == 1
    assert first["rows"][0]["application_id"] == older
    assert first["rows"][0]["candidate_name"] == "Older Waiting"
    assert first["rows"][0]["candidate_id"]
    second = client.get(
        "/api/reports/waiting", params={"limit": 1, "offset": 1, "job_id": str(data["job"])}
    ).json()
    assert second["total"] == 2 and second["rows"][0]["application_id"] == old
    beyond = client.get("/api/reports/waiting", params={"offset": 100}).json()
    assert beyond["rows"] == [] and beyond["total"] == 2
    export = client.get("/api/reports/waiting/export")
    assert export.status_code == 200
    assert "Older Waiting" in export.text and "Old Waiting" in export.text
    assert recent not in export.text and closed not in export.text
    assert "org_id" not in export.text


def test_waiting_report_filters_foreign_and_unassigned_jobs_and_observes_revocation(http):
    client, db, data = http
    allowed = applicant(client, db, data, "Assigned", 20)
    for foreign in (False, True):
        org = data["org"]
        if foreign:
            org = db.execute(
                "insert into organization(name,slug) values('Other',%s) returning id",
                (uuid.uuid4().hex,),
            ).fetchone()["id"]
            db.execute("select install_org_defaults(%s)", (org,))
        user = db.execute(
            "insert into app_user(email,full_name) values(%s,'Colleague') returning id",
            (f"{uuid.uuid4()}@waiting.test",),
        ).fetchone()["id"]
        db.execute("insert into membership(org_id,user_id,role) values(%s,%s,'admin')", (org, user))
        job = db.execute(
            "insert into job(org_id,reference,title,status,created_by)"
            " values(%s,%s,'Private','open',%s) returning id",
            (org, uuid.uuid4().hex, user),
        ).fetchone()["id"]
        applicant(client, db, {"org": org, "job": job, "user": user}, "Hidden", 20)
    login(client, data)
    assert client.get("/api/reports/waiting").json()["total"] == 2
    db.execute(
        "update membership set role='recruiter' where org_id=%s and user_id=%s",
        (data["org"], data["user"]),
    )
    result = client.get("/api/reports/waiting").json()
    assert result["total"] == 1 and result["rows"][0]["application_id"] == allowed
    db.execute(
        "update membership set is_active=false where org_id=%s and user_id=%s",
        (data["org"], data["user"]),
    )
    assert client.get("/api/reports/waiting").status_code in (401, 403)
