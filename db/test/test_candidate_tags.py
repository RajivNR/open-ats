"""Candidate tags: one vocabulary per organization, on people rather than applications."""

from __future__ import annotations

import uuid

from test_http import add_member, login
from test_http import http as http
from test_requisition_approvals import sign_in_as


def apply_as(client, data, first, email):
    response = client.post(
        f"/api/careers/{data['slug']}/jobs/{data['job']}/apply",
        json={"first_name": first, "last_name": "Tagged", "email": email,
              "consent_to_processing": True},
    )
    assert response.status_code == 200, response.text
    return response.json()["application_id"]


def candidate_of(db, application):
    return str(
        db.execute("select candidate_id from application where id=%s", (application,)).fetchone()[
            "candidate_id"
        ]
    )


def names(chips):
    return [chip["name"] for chip in chips]


def export_of(db, data, candidate):
    with db.transaction():
        db.execute(
            "select set_config('ats.org_id', %s, true), set_config('ats.user_id', %s, true)",
            (str(data["org"]), str(data["user"])),
        )
        return db.execute("select candidate_export(%s) as data", (candidate,)).fetchone()["data"]


def test_tags_are_named_once_follow_the_person_and_are_audited(http):
    client, db, data = http
    ana = candidate_of(db, apply_as(client, data, "Ana", "ana.tags@example.test"))
    # Someone with no application, so the two can be merged later.
    ben = str(db.execute(
        "insert into candidate (org_id, first_name, last_name) values (%s,'Ben','Tagged')"
        " returning id",
        (data["org"],),
    ).fetchone()["id"])
    login(client, data)

    first = client.post(
        f"/api/candidates/{ana}/tags", json={"name": "  Silver   medallist ", "colour": "amber"}
    )
    assert first.status_code == 201, first.text
    assert first.json() == [
        {"id": first.json()[0]["id"], "name": "Silver medallist", "colour": "amber"}
    ]
    tag = first.json()[0]["id"]
    # The same word in other letters is the same tag, and its colour stays.
    again = client.post(f"/api/candidates/{ben}/tags", json={"name": "silver MEDALLIST"})
    assert again.json() == first.json()
    twice = client.post(f"/api/candidates/{ana}/tags", json={"name": "Silver medallist"})
    assert twice.status_code == 201 and len(twice.json()) == 1
    client.post(f"/api/candidates/{ana}/tags", json={"name": "Relocating"})

    listed = client.get("/api/tags").json()
    assert [(t["name"], t["colour"], t["candidates"]) for t in listed] == [
        ("Relocating", "grey", 1), ("Silver medallist", "amber", 2)
    ]
    assert client.post("/api/tags", json={"name": "relocating"}).status_code == 409
    assert client.post("/api/tags", json={"name": "Bad", "colour": "black"}).status_code == 422
    assert client.post("/api/tags", json={"name": "x" * 41}).status_code == 422

    # Merged into Ben, Ana's tags read as Ben's, once each.
    merged = client.post(f"/api/candidates/{ben}/merge", json={"source_candidate_id": ana})
    assert merged.status_code == 200, merged.text
    assert names(client.get(f"/api/candidates/{ben}/tags").json()) == [
        "Relocating", "Silver medallist"
    ]
    assert client.get("/api/tags").json()[1]["candidates"] == 1

    # A child-table text match still returns the canonical person after merging.
    email_match = client.get("/api/candidates/search", params={"q": "ana.tags@example.test"})
    assert email_match.status_code == 200, email_match.text
    assert [hit["candidate_id"] for hit in email_match.json()["hits"]] == [ben]

    # Search filters by tag and shows the chips.
    found = client.get(f"/api/candidates/search?tag_id={tag}").json()
    assert [hit["candidate_id"] for hit in found["hits"]] == [ben]
    assert names(found["hits"][0]["tags"]) == ["Relocating", "Silver medallist"]
    nobody = client.post("/api/tags", json={"name": "Unused"}).json()["id"]
    assert client.get(f"/api/candidates/search?tag_id={nobody}").json()["total"] == 0

    # The board shows them on the card of Ana's application, now Ben's.
    cards = client.get(f"/api/jobs/{data['job']}/board").json()["cards"]
    assert {c["candidate_id"]: names(c["tags"]) for c in cards}[ana] == [
        "Relocating", "Silver medallist"
    ]

    # Removing takes it off the whole family.
    removed = client.delete(f"/api/candidates/{ben}/tags/{tag}")
    assert removed.status_code == 200 and names(removed.json()) == ["Relocating"]
    assert client.delete(f"/api/candidates/{ben}/tags/{tag}").status_code == 404

    actions = db.execute(
        "select action, entity_type, entity_id, after->>'tag_id' as tag from audit_log"
        " where org_id=%s and action like 'tag_%%' order by occurred_at, id",
        (data["org"],),
    ).fetchall()
    assert [(a["action"], a["entity_type"]) for a in actions][:2] == [
        ("tag_added", "candidate"), ("tag_added", "candidate")
    ]
    assert {(str(a["entity_id"]), a["tag"]) for a in actions if a["action"] == "tag_removed"} == {
        (ana, tag), (ben, tag)
    }
    assert export_of(db, data, ben)["tags"] == [
        {"tag": "Relocating", "tagged_at": export_of(db, data, ben)["tags"][0]["tagged_at"]}
    ]


def test_only_administrators_change_the_list_and_tagging_follows_profile_access(http):
    client, db, data = http
    application = apply_as(client, data, "Ana", "ana.access@example.test")
    ana = candidate_of(db, application)
    org = data["org"]
    for role in ("recruiter", "hiring_manager", "interviewer"):
        add_member(db, org, role, f"{role}-{data['slug']}@example.test", role.title())
    login(client, data)
    tag = client.post(f"/api/candidates/{ana}/tags", json={"name": "Strong"}).json()[0]["id"]

    # A recruiter tags only people they can reach; the rest do not exist for
    # them. Nor may they rename the list.
    sign_in_as(client, f"recruiter-{data['slug']}@example.test")
    assert client.get(f"/api/candidates/{ana}/tags").status_code == 404
    refused = client.post(f"/api/candidates/{ana}/tags", json={"name": "Mine"})
    assert refused.status_code == 404
    assert client.patch(f"/api/tags/{tag}", json={"name": "Stronger"}).status_code == 403
    assert client.delete(f"/api/tags/{tag}").status_code == 403
    assert names(client.get("/api/tags").json()) == ["Strong"]
    # Nothing was left behind by the refused attempt.
    assert db.execute("select count(*) as n from tag where org_id=%s", (org,)).fetchone()["n"] == 1

    # Put on the job, a hiring manager may tag its applicants.
    manager = db.execute(
        "select id from app_user where email=%s", (f"hiring_manager-{data['slug']}@example.test",)
    ).fetchone()["id"]
    db.execute(
        "insert into job_team_member (org_id, job_id, user_id, role)"
        " values (%s,%s,%s,'hiring_manager')",
        (org, data["job"], manager),
    )
    sign_in_as(client, f"hiring_manager-{data['slug']}@example.test")
    tagged = client.post(f"/api/candidates/{ana}/tags", json={"name": "Shortlist"})
    assert tagged.status_code == 201, tagged.text
    assert names(tagged.json()) == ["Shortlist", "Strong"]

    # An interviewer assigned to the applicant reads tags but never writes them.
    interviewer = db.execute(
        "select id from app_user where email=%s", (f"interviewer-{data['slug']}@example.test",)
    ).fetchone()["id"]
    from test_overview import book

    book(db, data, application, interviewer, when="1 day")
    sign_in_as(client, f"interviewer-{data['slug']}@example.test")
    assert names(client.get(f"/api/candidates/{ana}/tags").json()) == ["Shortlist", "Strong"]
    assert client.post(f"/api/candidates/{ana}/tags", json={"name": "Nope"}).status_code == 403
    assert client.delete(f"/api/candidates/{ana}/tags/{tag}").status_code == 403

    # Administrators rename, recolour and delete for everyone.
    sign_in_as(client, data["email"])
    renamed = client.patch(f"/api/tags/{tag}", json={"name": "Strong hire", "colour": "green"})
    assert renamed.status_code == 200
    assert (renamed.json()["name"], renamed.json()["colour"]) == ("Strong hire", "green")
    clash = client.patch(f"/api/tags/{tag}", json={"name": "shortlist"})
    assert clash.status_code == 409
    assert client.delete(f"/api/tags/{tag}").status_code == 204
    assert names(client.get(f"/api/candidates/{ana}/tags").json()) == ["Shortlist"]
    assert client.delete(f"/api/tags/{tag}").status_code == 404
    assert client.get(f"/api/candidates/{uuid.uuid4()}/tags").status_code == 404


def test_tagging_many_says_who_could_not_be_tagged(http):
    client, db, data = http
    people = [
        candidate_of(db, apply_as(client, data, name, f"{name.lower()}.many@example.test"))
        for name in ("Cy", "Di", "Ed")
    ]
    login(client, data)
    tag = client.post("/api/tags", json={"name": "Pipeline review", "colour": "blue"}).json()["id"]
    client.post(f"/api/candidates/{people[0]}/tags", json={"name": "Pipeline review"})
    stranger = str(uuid.uuid4())

    result = client.post(
        f"/api/tags/{tag}/candidates", json={"candidate_ids": [*people, people[1], stranger]}
    )
    assert result.status_code == 200, result.text
    assert result.json() == {"added": 2, "already": 1, "refused": [stranger]}
    assert client.get("/api/tags").json()[0]["candidates"] == 3
    assert client.post(
        f"/api/tags/{uuid.uuid4()}/candidates", json={"candidate_ids": people}
    ).status_code == 404
    assert client.post(f"/api/tags/{tag}/candidates", json={"candidate_ids": []}).status_code == 422
