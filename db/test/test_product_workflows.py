"""Real sessions, committed requests and tenant isolation for product workflows."""

from __future__ import annotations

import uuid

from test_http import apply, approve_offer, login
from test_http import http as http


def candidate_for(db, application):
    return db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]


def test_offer_approval_and_decisions_are_atomic(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    base = f"/api/applications/{application}/offers"
    response = client.post(base, json={"base_salary": "80000.00", "currency": "GBP"})
    assert response.status_code == 201, response.text
    offer = response.json()
    assert client.post(base, json={"base_salary": "90000", "currency": "GBP"}).status_code == 409
    action = base + f"/{offer['id']}/actions"
    assert (
        client.post(action, json={"expected_status": "draft", "action": "accept"}).status_code
        == 409
    )
    for current, verb, target in [
        ("draft", "submit", "pending_approval"),
        ("pending_approval", "approve", "approved"),
        ("approved", "extend", "extended"),
    ]:
        if verb == "approve":
            response = approve_offer(client, db, data, action)
        else:
            response = client.post(action, json={"expected_status": current, "action": verb})
        assert response.status_code == 200, response.text
        assert response.json()["status"] == target
    response = client.post(action, json={"expected_status": "extended", "action": "decline"})
    assert response.status_code == 422
    assert client.get(base).json()[0]["status"] == "extended"
    response = client.post(action, json={"expected_status": "extended", "action": "accept"})
    assert response.status_code == 200, response.text
    assert (
        client.post(action, json={"expected_status": "extended", "action": "accept"}).status_code
        == 409
    )
    decisions = client.get(f"/api/applications/{application}/history").json()
    # Recording the acceptance is the hire too (0101).
    assert [d["decision_type"] for d in decisions][-3:] == ["offer_extend", "offer_accept", "hire"]
    assert (
        db.execute(
            "select count(*) n from audit_log where org_id=%s and entity_type='offer'",
            (data["org"],),
        ).fetchone()["n"]
        >= 5
    )


def test_bulk_refusal_rolls_back_earlier_rows(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    person = client.post(
        "/api/candidates",
        json={"first_name": "Grace", "last_name": "Hopper", "email": "grace@example.test"},
    ).json()
    response = client.post(
        f"/api/candidates/{person['candidate']['id']}/applications",
        json={"job_id": str(data["job"])},
    )
    assert response.status_code == 201, response.text
    second = response.json()["application_id"]
    reason = client.get("/api/reason-codes?category=rejection").json()[0]["id"]
    assert (
        client.post(
            f"/api/applications/{second}/reject", json={"reason_code_id": reason}
        ).status_code
        == 200
    )
    count = db.execute(
        "select count(*) n from decision where org_id=%s", (data["org"],)
    ).fetchone()["n"]
    response = client.post(
        f"/api/jobs/{data['job']}/bulk-actions",
        json={
            "application_ids": [application, second],
            "action": "reject",
            "reason_code_id": reason,
        },
    )
    assert response.status_code == 422, response.text
    assert (
        db.execute("select count(*) n from decision where org_id=%s", (data["org"],)).fetchone()[
            "n"
        ]
        == count
    )
    assert (
        db.execute("select status from application where id=%s", (application,)).fetchone()[
            "status"
        ]
        == "active"
    )
    response = client.post(
        f"/api/jobs/{data['job']}/bulk-actions",
        json={"application_ids": [application], "action": "reject", "reason_code_id": reason},
    )
    assert response.status_code == 200, response.text


def test_import_reads_optional_columns_and_explains_bad_rows(http):
    client, db, data = http
    login(client, data)
    csv = (
        "first_name,last_name,email,current_title,current_company,city,country_code\n"
        'Zoë,Import,zoe.import@example.test,"Engineer, Platform",Acme,Leeds,GB\n'
        "No,Email,,,,,\n"
        "Bad,Country,bad.country@example.test,,,,gb\n"
    ).encode()
    result = client.post(
        "/api/candidates/import?dry_run=false", files={"file": ("people.csv", csv, "text/csv")}
    )
    assert result.status_code == 200, result.text
    rows = result.json()["rows"]
    assert [r["status"] for r in rows] == ["imported", "invalid", "invalid"]
    assert rows[1]["message"] == "Email is missing."
    assert rows[2]["message"] == "Country code must be two capital letters, such as GB."
    profile = client.get(f"/api/candidates/{rows[0]['candidate_id']}/profile").json()
    assert profile["candidate"]["first_name"] == "Zoë"
    assert profile["candidate"]["current_title"] == "Engineer, Platform"
    assert profile["candidate"]["current_company"] == "Acme"
    assert profile["candidate"]["city"] == "Leeds"


def test_import_preview_duplicates_and_profile_rows(http):
    client, db, data = http
    login(client, data)
    csv = (
        b"first_name,last_name,email,phone\n"
        b"Ada,Lovelace,ada@example.test,123\n"
        b"Ada,Again,ada@example.test,\n"
        b"Bad,Email,invalid,\n"
    )
    preview = client.post("/api/candidates/import", files={"file": ("people.csv", csv, "text/csv")})
    assert preview.status_code == 200, preview.text
    assert [r["status"] for r in preview.json()["rows"]] == ["ready", "duplicate", "invalid"]
    result = client.post(
        "/api/candidates/import?dry_run=false", files={"file": ("people.csv", csv, "text/csv")}
    )
    assert result.status_code == 200, result.text
    candidate = result.json()["rows"][0]["candidate_id"]
    assert candidate
    base = f"/api/candidates/{candidate}"
    response = client.post(
        base + "/experience", json={"company": "Analytical Engines", "title": "Engineer"}
    )
    assert response.status_code == 201, response.text
    row = response.json()["work_experience"][0]
    assert row["source"] == "recruiter" and row["confirmed_at"]
    assert (
        client.post(
            base + "/experience",
            json={"company": "X", "is_current": True, "end_date": "2025-01-01"},
        ).status_code
        == 422
    )
    assert client.post(base + "/education", json={"institution": "University"}).status_code == 201
    assert client.post(base + "/skills", json={"name": "Python"}).status_code == 201
    assert (
        client.patch(
            base + "/person", json={"first_name": "Augusta", "last_name": "Lovelace"}
        ).status_code
        == 200
    )
    assert client.delete(base + f"/rows/experience/{row['id']}").status_code == 200
    assert client.get(base + "/profile").json()["work_experience"] == []

    # Contact details carry their own ids, so each can be removed on its own.
    assert (
        client.post(base + "/contacts", json={"kind": "phone", "value": "+44 20 7946 0000"})
        .status_code
        == 201
    )
    profile = client.post(
        base + "/contacts", json={"kind": "github", "value": "https://github.com/ada"}
    ).json()
    email_count = len(profile["emails"])
    for kind in ("emails", "phones", "links"):
        assert profile[kind] and all(entry["id"] for entry in profile[kind])
    added = {
        "phones": next(p for p in profile["phones"] if p["phone"] == "+44 20 7946 0000"),
        "links": next(link for link in profile["links"] if link["url"] == "https://github.com/ada"),
    }
    for kind, entry in added.items():
        response = client.delete(base + f"/rows/{kind}/{entry['id']}")
        assert response.status_code == 200, response.text
        remaining = response.json()[kind]
        assert entry["id"] not in {r["id"] for r in remaining}
        assert len(remaining) == len(profile[kind]) - 1
    assert len(client.get(base + "/profile").json()["emails"]) == email_count


def test_reports_and_compensation_are_scoped(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    base = f"/api/applications/{application}/offers"
    assert client.post(base, json={"base_salary": "80000", "currency": "GBP"}).status_code == 201
    for report in (
        "pipeline",
        "stage-duration",
        "time-to-hire",
        "rejections",
        "sources",
        "interviewer-calibration",
        "ai-decisions",
        "data-requests",
        "retention",
    ):
        result = client.get(f"/api/reports/{report}")
        assert result.status_code == 200, result.text
        assert "total" in result.json()
    result = client.get("/api/reports/pipeline/export")
    assert result.status_code == 200 and "text/csv" in result.headers["content-type"]
    db.execute("update membership set role='interviewer' where user_id=%s", (data["user"],))
    assert client.get(base).status_code == 404
    assert client.get("/api/reports/pipeline").json()["rows"] == []
    assert client.get("/api/reports/data-requests").status_code == 403
    assert (
        client.post(
            f"/api/jobs/{data['job']}/bulk-actions",
            json={"application_ids": [str(uuid.uuid4())], "action": "reject"},
        ).status_code
        == 404
    )


def test_parsed_education_and_skills_can_be_confirmed_or_corrected_one_by_one(http):
    """Confirming keeps the machine's value and says a person checked it; a
    correction becomes the recruiter's own value. Skills behave as education does."""
    client, db, data = http
    draft = client.post(
        f"/api/careers/{data['slug']}/draft",
        files={
            "file": (
                "cv.txt",
                b"Ada Lovelace\nada@example.test\nEducation\nUniversity of London, 1999\n"
                b"Skills\nCOBOL, Python\n",
                "text/plain",
            )
        },
    )
    assert draft.status_code == 201, draft.text
    application = apply(client, data, draft.json()["draft_token"])
    login(client, data)
    base = f"/api/candidates/{candidate_for(db, application)}"
    profile = client.get(base + "/profile").json()
    skills = {s["name"]: s for s in profile["skills"]}
    assert skills
    assert all(s["source"] == "parsed" and not s["confirmed_at"] for s in skills.values())
    education = profile["education"][0]
    assert education["source"] == "parsed" and not education["confirmed_at"]

    first, second = sorted(skills)
    confirmed = client.patch(base + f"/skills/{skills[first]['id']}", json={})
    assert confirmed.status_code == 200, confirmed.text
    row = next(s for s in confirmed.json()["skills"] if s["id"] == skills[first]["id"])
    assert row["source"] == "parsed" and row["confirmed_at"] and row["name"] == first

    corrected = client.patch(base + f"/skills/{skills[second]['id']}", json={"name": "Rust"})
    assert corrected.status_code == 200, corrected.text
    row = next(s for s in corrected.json()["skills"] if s["id"] == skills[second]["id"])
    assert row["source"] == "recruiter" and row["confirmed_at"] and row["name"] == "Rust"

    confirmed = client.patch(base + f"/education/{education['id']}", json={})
    assert confirmed.status_code == 200, confirmed.text
    row = confirmed.json()["education"][0]
    assert row["source"] == "parsed" and row["confirmed_at"]
    assert client.patch(base + f"/skills/{uuid.uuid4()}", json={}).status_code == 404
