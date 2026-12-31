"""Finding people who are probably the same person under two records (0093)."""

from __future__ import annotations

from test_http import add_member, login
from test_http import http as http
from test_outreach import sourced
from test_requisition_approvals import sign_in_as


def person(db, data, first, email, *, phone=None, linkedin=None, last="Sourced", company=None):
    candidate = sourced(db, data, first, email)
    db.execute(
        "update candidate set last_name = %s, current_company = %s where id = %s",
        (last, company, candidate),
    )
    if phone:
        db.execute(
            "insert into candidate_phone (org_id, candidate_id, phone) values (%s, %s, %s)",
            (data["org"], candidate, phone),
        )
    if linkedin:
        db.execute(
            "insert into candidate_link (org_id, candidate_id, kind, url)"
            " values (%s, %s, 'linkedin', %s)",
            (data["org"], candidate, linkedin),
        )
    return candidate


def pairs(client, path="/api/candidates/duplicates"):
    response = client.get(path)
    assert response.status_code == 200, response.text
    return response.json()


def ids(pair):
    return {pair["first"]["candidate_id"], pair["second"]["candidate_id"]}


def test_records_sharing_a_phone_profile_or_name_and_employer_are_offered(http):
    client, db, data = http
    ada = person(db, data, "Ada", "ada@home.test", phone="+44 7700 900123",
                 linkedin="https://www.linkedin.com/in/ada-l/")
    ada_work = person(db, data, "Ada", "ada@work.test", phone="07700 900123",
                      linkedin="http://linkedin.com/in/ADA-L")
    bo = person(db, data, "Bo", "bo@one.test", last="Ng", company="Stripe")
    bo_again = person(db, data, "Bo", "bo@two.test", last="Ng", company="stripe ")
    person(db, data, "Bo", "bo@three.test", last="Ng", company="Monzo")
    person(db, data, "Cy", "cy@example.test", phone="+1 202 555 0147")
    login(client, data)

    found = pairs(client)
    assert [ids(p) for p in found] == [{ada, ada_work}, {bo, bo_again}]
    strongest = found[0]
    assert strongest["reasons"] == ["linkedin", "phone"]
    assert strongest["reason_labels"] == ["Same LinkedIn profile", "Same phone number"]
    sides = {strongest["first"]["candidate_id"]: strongest["first"],
             strongest["second"]["candidate_id"]: strongest["second"]}
    assert sides[ada_work]["emails"] == ["ada@work.test"] and not strongest["blocked"]
    assert found[1]["reasons"] == ["name_and_employer"]

    # On one person's profile: only their own pairs.
    assert [ids(p) for p in pairs(client, f"/api/candidates/{bo}/duplicates")] == [{bo, bo_again}]

    # Different people after all: not offered again.
    dismissed = client.post("/api/candidates/duplicates/not-the-same",
                            json={"first_id": bo_again, "second_id": bo})
    assert dismissed.status_code == 204
    assert [ids(p) for p in pairs(client)] == [{ada, ada_work}]
    assert db.execute(
        "select count(*) as n from audit_log where entity_type = 'candidate_distinct_pair'"
        " and org_id = %s", (data["org"],),
    ).fetchone()["n"] == 1

    # Merged: one record, so no pair.
    merged = client.post(f"/api/candidates/{ada}/merge", json={"source_candidate_id": ada_work})
    assert merged.status_code == 200, merged.text
    assert pairs(client) == []


def test_a_pair_with_live_applications_to_one_job_says_it_cannot_merge_yet(http):
    client, db, data = http
    first = person(db, data, "Di", "di@one.test", phone="07700 900555")
    second = person(db, data, "Di", "di@two.test", phone="+447700900555")
    for candidate in (first, second):
        db.execute(
            "insert into application (org_id, candidate_id, job_id, created_by)"
            " values (%s, %s, %s, %s)",
            (data["org"], candidate, data["job"], data["user"]),
        )
    login(client, data)
    [pair] = pairs(client)
    assert pair["blocked"] and pair["first"]["live_applications"] == 1


def test_only_administrators_review_duplicates(http):
    client, db, data = http
    one = person(db, data, "Ed", "ed@one.test", phone="07700 900777")
    two = person(db, data, "Ed", "ed@two.test", phone="07700 900777")
    email = f"recruiter-{data['slug']}@example.test"
    add_member(db, data["org"], "recruiter", email)
    sign_in_as(client, email)
    assert client.get("/api/candidates/duplicates").status_code == 403
    assert client.get(f"/api/candidates/{one}/duplicates").status_code == 403
    assert client.post("/api/candidates/duplicates/not-the-same",
                       json={"first_id": one, "second_id": two}).status_code == 403
    sign_in_as(client, data["email"])
    same = client.post("/api/candidates/duplicates/not-the-same",
                       json={"first_id": one, "second_id": one})
    assert same.status_code == 422
