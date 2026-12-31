"""Offers awaiting approval, on the Overview of whoever may approve them: every
owner and administrator except the person who drafted the offer."""

from __future__ import annotations

from test_hiring_team import sign_in
from test_http import add_member, login
from test_http import http as http
from test_overview import apply_as


def offer(db, data, application, author, status="pending_approval"):
    return db.execute(
        "insert into offer (org_id, application_id, status, base_salary, currency, pay_interval,"
        " created_by) values (%s,%s,%s,95000,'EUR','year',%s) returning id",
        (data["org"], application, status, author),
    ).fetchone()["id"]


def test_an_offer_waits_for_an_administrator_who_did_not_draft_it(http):
    client, db, data = http
    application = apply_as(client, data, "Priya", "priya.queue@example.test")
    riley_email = f"riley-{data['slug']}@example.test"
    riley = add_member(db, data["org"], "recruiter", riley_email, "Riley")
    sam_email = f"sam-{data['slug']}@example.test"
    add_member(db, data["org"], "admin", sam_email, "Sam")
    waiting = offer(db, data, application, riley)
    offer(db, data, application, riley, status="draft")
    mine = offer(db, data, application, data["user"])

    login(client, data)
    rows = client.get("/api/approvals/offers").json()
    # The owner of this test's organization drafted one of them: not theirs to approve.
    assert [row["offer_id"] for row in rows] == [str(waiting)]
    assert rows[0]["candidate_name"] == "Priya Tester"
    assert (rows[0]["currency"], rows[0]["base_salary"], rows[0]["drafted_by_name"]) == (
        "EUR", 95000, "Riley",
    )

    sign_in(client, sam_email)
    assert {row["offer_id"] for row in client.get("/api/approvals/offers").json()} == {
        str(waiting), str(mine),
    }
    sign_in(client, riley_email)
    assert client.get("/api/approvals/offers").json() == []
