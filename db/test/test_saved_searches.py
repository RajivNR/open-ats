"""Saved candidate searches, what is new in them, and the email about it (0093)."""

from __future__ import annotations

from test_http import add_member, login
from test_http import http as http
from test_requisition_approvals import sign_in_as


def run(client):
    from ats.core.saved_searches import send_saved_search_alerts

    return client.portal.call(send_saved_search_alerts)


def applicant(client, data, first, email):
    response = client.post(
        f"/api/careers/{data['slug']}/jobs/{data['job']}/apply",
        json={"first_name": first, "last_name": "Search", "email": email,
              "consent_to_processing": True},
    )
    assert response.status_code == 200, response.text
    return response.json()["application_id"]


def alerts(db, org):
    return db.execute(
        "select to_address::text as to_address, subject, body_text from system_email"
        " where org_id = %s and purpose = 'saved_search' order by created_at",
        (org,),
    ).fetchall()


def age(db, saved, interval="2 days"):
    """Make a saved search older than the people the test adds next."""
    db.execute(
        "update saved_search set created_at = created_at - %s::interval,"
        " last_viewed_at = last_viewed_at - %s::interval where id = %s",
        (interval, interval, saved),
    )


def test_a_saved_search_counts_who_is_new_since_it_was_opened(http):
    client, db, data = http
    applicant(client, data, "Ana", "ana@example.test")
    login(client, data)
    made = client.post("/api/saved-searches",
                       json={"name": "Engineers", "filters": {"job": str(data["job"])}})
    assert made.status_code == 201, made.text
    saved = made.json()
    assert saved["filters"] == {"q": None, "review": None, "tag": None, "status": None,
                                "job": str(data["job"]), "stage": None, "source": None,
                                "skill": None}
    assert saved["new_count"] == 0 and not saved["alert"]
    applicant(client, data, "Ben", "ben@example.test")
    [listed] = client.get("/api/saved-searches").json()
    assert listed["new_count"] == 1

    # Opening it gives its filters and when "new" begins, then nothing is new.
    opened = client.post(f"/api/saved-searches/{saved['id']}/open").json()
    assert opened["filters"]["job"] == str(data["job"])
    fresh = client.get(
        "/api/candidates/search", params={"job_id": str(data["job"]),
                                          "new_since": opened["new_since"]},
    ).json()
    assert [hit["name"] for hit in fresh["hits"]] == ["Ben Search"]
    assert client.get("/api/saved-searches").json()[0]["new_count"] == 0

    # Names are each person's own; filters are only the page's own.
    assert client.post("/api/saved-searches",
                       json={"name": " engineers ", "filters": {}}).status_code == 409
    assert client.post("/api/saved-searches",
                       json={"name": "Odd", "filters": {"salary": "high"}}).status_code == 422
    renamed = client.patch(f"/api/saved-searches/{saved['id']}",
                           json={"name": "Backend engineers", "filters": {"q": "python"}})
    assert renamed.json()["name"] == "Backend engineers"
    assert renamed.json()["filters"]["q"] == "python"

    # Nobody else sees or changes it.
    email = f"recruiter-{data['slug']}@example.test"
    add_member(db, data["org"], "recruiter", email)
    sign_in_as(client, email)
    assert client.get("/api/saved-searches").json() == []
    assert client.delete(f"/api/saved-searches/{saved['id']}").status_code == 404
    sign_in_as(client, data["email"])
    assert client.delete(f"/api/saved-searches/{saved['id']}").status_code == 204


def test_new_people_matching_are_emailed_at_most_once_a_day(http):
    client, db, data = http
    login(client, data)
    saved = client.post(
        "/api/saved-searches",
        json={"name": "Engineers", "filters": {"job": str(data["job"])}, "alert": True},
    ).json()
    assert run(client) == 0 and alerts(db, data["org"]) == []

    applicant(client, data, "Ana", "ana@example.test")
    applicant(client, data, "Ben", "ben@example.test")
    db.execute("update saved_search set last_checked_at = null where id = %s", (saved["id"],))
    assert run(client) == 1
    [sent] = alerts(db, data["org"])
    assert sent["to_address"] == data["email"]
    assert sent["subject"] == "2 new people match “Engineers”"
    assert "- Ana Search" in sent["body_text"] and "- Ben Search" in sent["body_text"]
    assert f"https://ats.example.test/candidates?saved={saved['id']}" in sent["body_text"]

    # Not again the same day, however many arrive.
    applicant(client, data, "Cy", "cy@example.test")
    db.execute("update saved_search set last_checked_at = null where id = %s", (saved["id"],))
    assert run(client) == 0 and len(alerts(db, data["org"])) == 1

    # Someone who turned team emails off is not emailed.
    db.execute(
        "update saved_search set last_checked_at = null,"
        " last_alerted_at = now() - interval '2 days' where id = %s",
        (saved["id"],),
    )
    db.execute("update app_user set email_notifications = false where id = %s", (data["user"],))
    assert run(client) == 0 and len(alerts(db, data["org"])) == 1


def test_turning_the_email_on_counts_from_then(http):
    client, db, data = http
    applicant(client, data, "Ana", "ana@example.test")
    login(client, data)
    saved = client.post("/api/saved-searches",
                        json={"name": "Everyone", "filters": {}}).json()
    age(db, saved["id"])
    on = client.patch(f"/api/saved-searches/{saved['id']}", json={"alert": True})
    assert on.status_code == 200 and on.json()["alert"]
    # Ana was there before the email was asked for.
    assert run(client) == 0
