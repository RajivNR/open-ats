"""Acting on many people from the Candidates list, and exporting them (0093)."""

from __future__ import annotations

import csv
import io

from test_http import add_member, login
from test_http import http as http
from test_outreach import sequence, sourced
from test_requisition_approvals import sign_in_as


def open_job(db, data, reference="TEST-2", title="Platform Engineer"):
    return str(
        db.execute(
            "insert into job (org_id, reference, title, status, created_by)"
            " values (%s, %s, %s, 'open', %s) returning id",
            (data["org"], reference, title, data["user"]),
        ).fetchone()["id"]
    )


def test_many_people_join_a_job_and_whoever_cannot_is_named(http):
    client, db, data = http
    ana = sourced(db, data, "Ana", "ana@example.test")
    ben = sourced(db, data, "Ben", "ben@example.test")
    job = open_job(db, data)
    login(client, data)
    first = client.post(f"/api/candidates/{ben}/applications", json={"job_id": job})
    assert first.status_code == 201, first.text

    added = client.post("/api/candidates/bulk",
                        json={"action": "job", "job_id": job, "candidate_ids": [ana, ben, ana]})
    assert added.status_code == 200, added.text
    assert added.json() == {"done": 1, "skipped": [{
        "candidate_id": ben, "name": "Ben Sourced",
        "reason": "This candidate already has a live application for this job.",
    }]}
    row = db.execute("select is_prospect from application where candidate_id = %s and job_id = %s",
                     (ana, job)).fetchone()
    assert row["is_prospect"]

    db.execute("update job set status = 'closed' where id = %s", (job,))
    closed = client.post("/api/candidates/bulk",
                         json={"action": "job", "job_id": job, "candidate_ids": [ana]})
    assert closed.status_code == 403
    assert client.post("/api/candidates/bulk",
                       json={"action": "job", "candidate_ids": [ana]}).status_code == 422


def test_many_people_start_an_outreach_sequence(http):
    client, db, data = http
    ana = sourced(db, data, "Ana", "ana@example.test")
    ben = sourced(db, data, "Ben", "ben@example.test")
    login(client, data)
    db.execute(
        "insert into application (org_id, candidate_id, job_id, created_by)"
        " values (%s, %s, %s, %s)",
        (data["org"], ben, data["job"], data["user"]),
    )
    made = sequence(client)
    started = client.post(
        "/api/candidates/bulk",
        json={"action": "outreach", "sequence_id": made["id"], "job_id": str(data["job"]),
              "candidate_ids": [ana, ben]},
    )
    assert started.status_code == 200, started.text
    assert started.json()["done"] == 1
    assert started.json()["skipped"] == [{
        "candidate_id": ben, "name": "Ben Sourced",
        "reason": "They are already in the hiring process for Engineer.",
    }]
    assert db.execute("select count(*) as n from outreach_enrollment where candidate_id = %s",
                      (ana,)).fetchone()["n"] == 1


def test_an_export_is_a_spreadsheet_of_whom_the_caller_can_see_and_is_recorded(http):
    client, db, data = http
    ana = sourced(db, data, "Ana", "ana@example.test")
    eve = sourced(db, data, "=HYPERLINK(evil)", "eve@example.test")
    db.execute("update candidate set current_title = 'Engineer', city = 'Leeds' where id = %s",
               (ana,))
    login(client, data)
    exported = client.post("/api/candidates/export", json={"candidate_ids": [eve, ana]})
    assert exported.status_code == 200, exported.text
    assert exported.headers["content-type"].startswith("text/csv")
    assert "candidates.csv" in exported.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(exported.text.lstrip("﻿"))))
    assert rows[0][:3] == ["Name", "Email", "Phone"]
    # In the order chosen, and a name that looks like a formula is not run as one.
    assert rows[1][0] == "'=HYPERLINK(evil) Sourced"
    assert rows[2][:6] == ["Ana Sourced", "ana@example.test", "", "Engineer", "", "Leeds"]
    assert rows[2][-1] == f"https://ats.example.test/candidates/{ana}"
    audit = db.execute(
        "select after from audit_log where org_id = %s and action = 'export'", (data["org"],)
    ).fetchone()
    assert audit["after"]["count"] == 2

    # Only for those who manage people.
    email = f"interviewer-{data['slug']}@example.test"
    add_member(db, data["org"], "interviewer", email)
    sign_in_as(client, email)
    assert client.post("/api/candidates/export", json={"candidate_ids": [ana]}).status_code == 403
    assert client.post("/api/candidates/bulk", json={
        "action": "job", "job_id": str(data["job"]), "candidate_ids": [ana]}).status_code == 403
