"""Getting a new hire ready to start, from an accepted offer (0095)."""

from __future__ import annotations

import csv
import datetime as dt
import io

from test_candidate_portal import enter_portal
from test_http import add_member, apply, approve_offer, login
from test_http import http as http
from test_offer_chains import act
from test_requisition_approvals import sign_in_as


def accepted(client, db, data, start_date):
    application = apply(client, data)
    rita = add_member(db, data["org"], "recruiter", f"rita-{data['slug']}@example.test",
                      "Rita Recruiter")
    db.execute(
        "insert into job_team_member (org_id, job_id, user_id, role)"
        " values (%s, %s, %s, 'recruiter')",
        (data["org"], data["job"], rita),
    )
    login(client, data)
    offer = client.post(f"/api/applications/{application}/offers",
                        json={"base_salary": 90000, "currency": "GBP", "pay_interval": "year",
                              "start_date": start_date.isoformat()}).json()["id"]
    actions = f"/api/applications/{application}/offers/{offer}/actions"
    act(client, application, offer, "draft", "submit")
    approve_offer(client, db, data, actions)
    act(client, application, offer, "approved", "extend")
    done = act(client, application, offer, "extended", "accept")
    assert done.status_code == 200, done.text
    return application, offer, str(rita)


def test_an_accepted_offer_starts_the_checklist_and_tells_the_hr_system(http):
    client, db, data = http
    endpoint = db.execute(
        "insert into webhook_endpoint (org_id, url, secret, events, is_active)"
        " values (%s, 'https://hr.example.test/hook', 'shh', array['onboarding.started'], true)"
        " returning id",
        (data["org"],),
    ).fetchone()["id"]
    start = dt.date.today() + dt.timedelta(days=21)
    application, offer, rita = accepted(client, db, data, start)

    starter = client.get(f"/api/applications/{application}/onboarding").json()
    assert starter["start_date"] == start.isoformat() and starter["status"] == "preparing"
    assert starter["name"] == "Ada Lovelace" and starter["job_title"] == "Engineer"
    team = [t for t in starter["tasks"] if not t["for_candidate"]]
    mine = [t for t in starter["tasks"] if t["for_candidate"]]
    assert team[0]["title"] == "Check the right to work" and team[0]["assignee_id"] == rita
    assert team[0]["due_date"] == (start - dt.timedelta(days=7)).isoformat()
    assert [t["title"] for t in mine] == ["Send your right-to-work documents",
                                          "Send your bank details to payroll"]
    assert all(t["assignee_id"] is None for t in mine)
    delivery = db.execute(
        "select event_type, payload from webhook_delivery where endpoint_id = %s", (endpoint,)
    ).fetchone()
    assert delivery["event_type"] == "onboarding.started"
    assert delivery["payload"]["data"]["start_date"] == start.isoformat()
    assert "Ada" not in str(delivery["payload"])  # identifiers only, never names

    # The team fills in the first day and works through its items.
    url = f"/api/onboarding/{starter['id']}"
    changed = client.patch(url, json={"first_day_notes": "9:30 at reception, ask for Rita.",
                                      "welcome_note": "We are so glad you are joining."})
    assert changed.json()["first_day_notes"].startswith("9:30")
    ticked = client.patch(f"{url}/tasks/{team[0]['id']}", json={"done": True}).json()
    assert ticked["done"] == 1 and ticked["tasks"][0]["done_by_name"] == "Owner"
    added = client.post(f"{url}/tasks", json={"title": "Book a welcome lunch",
                                              "assignee_id": rita}).json()
    assert added["tasks"][-1]["title"] == "Book a welcome lunch" and added["total"] == 8
    assert [s["id"] for s in client.get("/api/onboarding").json()] == [starter["id"]]

    # The new hire sees the first day, the welcome and their own items.
    enter_portal(client, db, data, "ada@example.test")
    [hire] = client.get("/api/portal/me").json()["onboarding"]
    assert hire["first_day_notes"] == "9:30 at reception, ask for Rita."
    assert [t["title"] for t in hire["tasks"]] == [t["title"] for t in mine]
    done = client.post(f"/api/portal/onboarding/tasks/{hire['tasks'][0]['id']}/done")
    assert done.status_code == 200 and done.json()["onboarding"][0]["tasks"][0]["done"]
    # Not the team's items.
    assert client.post(f"/api/portal/onboarding/tasks/{team[1]['id']}/done").status_code in (
        403, 404)

    sign_in_as(client, data["email"])
    after = client.get(f"/api/applications/{application}/onboarding").json()
    theirs = next(t for t in after["tasks"] if t["id"] == hire["tasks"][0]["id"])
    assert theirs["done_by_candidate"]


def test_the_team_is_reminded_a_week_and_a_day_before_the_start(http):
    client, db, data = http
    start = dt.date.today() + dt.timedelta(days=6)
    application, _, rita = accepted(client, db, data, start)

    def run():
        from ats.core.email_config import site_address
        from ats.db import unscoped_tx

        async def go():
            async with unscoped_tx() as conn:
                row = await (await conn.execute(
                    "select onboarding_reminders(%s) as n", (site_address(),))).fetchone()
            return row["n"]

        return client.portal.call(go)

    assert run() >= 1 and run() == 0
    [told] = db.execute(
        "select to_address::text as to_address, subject, body_text from system_email"
        " where org_id = %s and purpose = 'onboarding_reminder'",
        (data["org"],),
    ).fetchall()
    assert told["to_address"] == f"rita-{data['slug']}@example.test"
    assert "Ada Lovelace starts" in told["subject"] and "- Order equipment" in told["body_text"]

    # Moving the start to tomorrow reminds again, the day before.
    starter = client.get(f"/api/applications/{application}/onboarding").json()
    client.patch(f"/api/onboarding/{starter['id']}",
                 json={"start_date": (dt.date.today() + dt.timedelta(days=1)).isoformat()})
    assert run() >= 1
    subjects = [r["subject"] for r in db.execute(
        "select subject from system_email where org_id = %s and purpose = 'onboarding_reminder'"
        " order by created_at", (data["org"],)).fetchall()]
    assert subjects[-1].startswith("Ada Lovelace starts tomorrow")


def test_the_list_of_starters_leaves_as_a_recorded_spreadsheet(http):
    client, db, data = http
    accepted(client, db, data, dt.date.today() + dt.timedelta(days=30))
    exported = client.get("/api/onboarding/export.csv")
    assert exported.status_code == 200, exported.text
    rows = list(csv.reader(io.StringIO(exported.text.lstrip("﻿"))))
    assert rows[0][:4] == ["Name", "Email", "Job", "Start date"]
    assert rows[1][:3] == ["Ada Lovelace", "ada@example.test", "Engineer"]
    assert rows[1][4:7] == ["90000.00", "GBP", "year"]
    assert db.execute(
        "select count(*) as n from audit_log where org_id = %s and entity_type = 'onboarding'"
        " and action = 'export'", (data["org"],),
    ).fetchone()["n"] == 1
    email = f"interviewer-{data['slug']}@example.test"
    add_member(db, data["org"], "interviewer", email)
    sign_in_as(client, email)
    assert client.get("/api/onboarding/export.csv").status_code == 403


def test_the_start_checklist_is_the_organizations_own(http):
    client, db, data = http
    login(client, data)
    default = client.get("/api/settings/onboarding-checklist").json()
    assert default[0]["title"] == "Check the right to work" and len(default) == 7
    saved = client.put("/api/settings/onboarding-checklist", json={"items": [
        {"title": "Laptop", "due_days_before_start": 10},
        {"title": "Tell us your T-shirt size", "for_candidate": True}]})
    assert [i["title"] for i in saved.json()] == ["Laptop", "Tell us your T-shirt size"]
    assert client.put("/api/settings/onboarding-checklist", json={"items": []}).status_code == 422
    email = f"recruiter-{data['slug']}@example.test"
    add_member(db, data["org"], "recruiter", email)
    sign_in_as(client, email)
    assert client.put("/api/settings/onboarding-checklist",
                      json={"items": [{"title": "Mine"}]}).status_code == 403
