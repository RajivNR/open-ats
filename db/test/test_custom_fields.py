"""Custom fields on candidates and jobs (migration 0128)."""

from __future__ import annotations

from test_http import PASSWORD, add_member, apply, login
from test_http import http as http


def test_admins_define_fields_and_values_are_checked_against_their_type(http):
    client, db, data = http
    application = apply(client, data)
    candidate = str(
        db.execute("select candidate_id from application where id=%s", (application,)).fetchone()[
            "candidate_id"
        ]
    )
    login(client, data)
    notice = client.post(
        "/api/custom-fields",
        json={"entity": "candidate", "label": "Notice period (days)", "kind": "number"},
    )
    assert notice.status_code == 201 and notice.json()["key"] == "notice_period_days"
    mode = client.post(
        "/api/custom-fields",
        json={
            "entity": "candidate",
            "label": "Work mode",
            "kind": "choice",
            "options": ["Office", "Hybrid", "Remote"],
        },
    )
    assert mode.status_code == 201
    assert (
        client.post(
            "/api/custom-fields", json={"entity": "candidate", "label": "Work mode", "kind": "text"}
        ).status_code
        == 409
    )
    assert (
        client.post(
            "/api/custom-fields",
            json={"entity": "job", "label": "Wave", "kind": "choice", "options": ["Only one"]},
        ).status_code
        == 422
    )

    url = f"/api/candidates/{candidate}/custom-fields"
    assert client.put(url, json={"values": {"notice_period_days": "soon"}}).status_code == 422
    assert client.put(url, json={"values": {"work_mode": "Moon"}}).status_code == 422
    assert client.put(url, json={"values": {"nope": 1}}).status_code == 422
    saved = client.put(url, json={"values": {"notice_period_days": "30", "work_mode": "Hybrid"}})
    assert saved.status_code == 200 and saved.json()["values"] == {
        "notice_period_days": 30,
        "work_mode": "Hybrid",
    }
    cleared = client.put(url, json={"values": {"work_mode": None}})
    assert cleared.json()["values"] == {"notice_period_days": 30}

    # A field's type cannot change once made; archiving hides it from forms.
    changed = client.put(
        f"/api/custom-fields/{notice.json()['id']}", json={"label": "Notice", "kind": "text"}
    )
    assert changed.status_code == 422
    archived = client.put(
        f"/api/custom-fields/{mode.json()['id']}",
        json={
            "label": "Work mode",
            "kind": "choice",
            "options": ["Office", "Hybrid"],
            "archived": True,
        },
    )
    assert archived.status_code == 200
    assert [f["key"] for f in client.get(url).json()["fields"]] == ["notice_period_days"]

    add_member(db, data["org"], "interviewer", "ivy@fields.test")
    client.cookies.clear()
    client.post("/api/auth/login", json={"email": "ivy@fields.test", "password": PASSWORD})
    assert (
        client.post(
            "/api/custom-fields", json={"entity": "job", "label": "Cost centre", "kind": "text"}
        ).status_code
        == 403
    )


def test_job_fields_are_set_by_people_who_manage_the_job(http):
    client, db, data = http
    login(client, data)
    client.post(
        "/api/custom-fields", json={"entity": "job", "label": "Cost centre", "kind": "text"}
    )
    saved = client.put(
        f"/api/jobs/{data['job']}/custom-fields", json={"values": {"cost_centre": "ENG-42"}}
    )
    assert saved.status_code == 200 and saved.json()["values"] == {"cost_centre": "ENG-42"}
