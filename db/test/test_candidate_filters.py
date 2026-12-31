"""Candidate search filters: status, job and stage describe one application together."""

from __future__ import annotations

from test_candidate_tags import candidate_of
from test_http import http as http
from test_http import login


def test_status_job_and_stage_filter_the_same_application(http):
    client, db, data = http
    login(client, data)

    def applicant(first):
        response = client.post(
            f"/api/careers/{data['slug']}/jobs/{data['job']}/apply",
            json={
                "first_name": first,
                "last_name": "Filter",
                "email": f"{first.lower()}@example.test",
                "consent_to_processing": True,
            },
        )
        assert response.status_code == 200, response.text
        return response.json()["application_id"]

    ada_application, bea_application = applicant("Ada"), applicant("Bea")
    ada, bea = candidate_of(db, ada_application), candidate_of(db, bea_application)
    other = db.execute(
        "insert into job (org_id, reference, title, status, created_by)"
        " values (%s, 'OTHER', 'Designer', 'open', %s) returning id",
        (data["org"], data["user"]),
    ).fetchone()["id"]
    added = client.post(f"/api/candidates/{ada}/applications", json={"job_id": str(other)})
    assert added.status_code == 201, added.text
    reason = db.execute(
        "select id from reason_code where org_id=%s and code='skills_gap'", (data["org"],)
    ).fetchone()["id"]
    rejected = client.post(
        f"/api/applications/{ada_application}/reject", json={"reason_code_id": str(reason)}
    )
    assert rejected.status_code == 200, rejected.text
    first_stage = db.execute(
        "select id from job_stage where job_id=%s order by position limit 1", (data["job"],)
    ).fetchone()["id"]

    def found(query):
        response = client.get(f"/api/candidates/search?{query}")
        assert response.status_code == 200, response.text
        return sorted(hit["candidate_id"] for hit in response.json()["hits"])

    assert found("status_filter=rejected") == [ada]
    assert found(f"job_id={data['job']}") == sorted([ada, bea])
    assert found(f"status_filter=rejected&job_id={data['job']}") == [ada]
    # Ada was turned down for the first job, not this one, where she is still in process.
    assert found(f"status_filter=rejected&job_id={other}") == []
    assert found(f"status_filter=active&job_id={other}") == [ada]
    assert found(f"status_filter=active&job_id={data['job']}&stage_id={first_stage}") == [bea]
    assert found(f"job_id={data['job']}&stage_id={first_stage}&q=Bea") == [bea]
