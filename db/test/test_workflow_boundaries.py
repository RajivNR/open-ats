"""Regressions where one workflow's state changes what another may do."""

from __future__ import annotations

import datetime as dt

import pytest
from test_http import apply, login
from test_http import http as http
from test_scheduling import create, iso, request_body, soon


def test_an_offer_author_cannot_approve_their_own_offer(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    base = f"/api/applications/{application}/offers"
    offer = client.post(base, json={"base_salary": "80000", "currency": "GBP"}).json()
    action = f"{base}/{offer['id']}/actions"
    assert (
        client.post(action, json={"expected_status": "draft", "action": "submit"}).status_code
        == 200
    )
    refused = client.post(action, json={"expected_status": "pending_approval", "action": "approve"})
    assert refused.status_code == 403, refused.text
    row = db.execute("select status, approved_by from offer where id=%s", (offer["id"],)).fetchone()
    assert row == {"status": "pending_approval", "approved_by": None}


def test_editing_an_offer_cannot_set_an_expiry_in_the_past(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    base = f"/api/applications/{application}/offers"
    terms = {"base_salary": "80000", "currency": "GBP"}
    offer = client.post(base, json=terms).json()
    refused = client.put(
        f"{base}/{offer['id']}",
        json={
            **terms,
            "expires_at": (dt.datetime.now(dt.UTC) - dt.timedelta(days=1)).isoformat(),
        },
    )
    assert refused.status_code == 422, refused.text
    assert (
        db.execute("select expires_at from offer where id=%s", (offer["id"],)).fetchone()[
            "expires_at"
        ]
        is None
    )


def test_withdrawal_stops_existing_and_new_scheduling_links(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    options = {"mode": "offered_times", "offered_starts": [iso(soon(3, 9))]}
    issued, token = create(client, application, **options)
    reason = client.get("/api/reason-codes?category=withdrawal").json()[0]["id"]
    assert (
        client.post(
            f"/api/applications/{application}/actions",
            json={
                "action": "withdraw",
                "reason_code_id": reason,
                "note": "Accepted elsewhere",
            },
        ).status_code
        == 200
    )
    assert client.get(f"/api/scheduling/{token}").status_code == 410
    refused = client.post(
        f"/api/scheduling/{token}/book", json={"start": options["offered_starts"][0]}
    )
    assert refused.status_code == 410, refused.text
    base = f"/api/applications/{application}/scheduling-requests"
    assert client.post(base, json=request_body(**options)).status_code == 409
    assert (
        client.post(
            f"{base}/{issued['request']['id']}/link", json={"email_candidate": False}
        ).status_code
        == 409
    )
    # Never booked by the refused link; cancelled with the application it belonged to (0100).
    assert (
        db.execute(
            "select status from interview where id=%s", (issued["request"]["interview_id"],)
        ).fetchone()["status"]
        == "cancelled"
    )


@pytest.mark.parametrize(
    "patch", [{"scheduled_start": None}, {"scheduled_end": None}, {"send_invites": None}]
)
def test_an_empty_interview_patch_cannot_create_an_invalid_scheduled_interview(http, patch):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    base = f"/api/applications/{application}/interviews"
    response = client.post(base, json={"kind": "technical", "title": "Technical"})
    assert response.status_code == 201, response.text
    interview = response.json()[0]
    response = client.patch(f"{base}/{interview['id']}", json=patch)
    assert response.status_code == (422 if "send_invites" in patch else 200), response.text
    row = db.execute(
        "select status, scheduled_start from interview where id=%s", (interview["id"],)
    ).fetchone()
    assert row == {"status": "unscheduled", "scheduled_start": None}
