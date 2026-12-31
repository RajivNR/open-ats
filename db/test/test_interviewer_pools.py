"""Interviewer pools: training by shadowing, sign-off, and balancing interviewers' weeks."""

from __future__ import annotations

import datetime as dt

from test_http import add_member, apply, login
from test_http import http as http
from test_requisition_approvals import sign_in_as


def people(db, data, *names):
    found = {}
    for name, role in names:
        email = f"{name.lower()}-{data['slug']}@example.test"
        found[name] = str(add_member(db, data["org"], role, email, f"{name} Person"))
        found[f"{name}_email"] = email
    return found


def pool(client, name="System design", shadows=1, reverse=1):
    made = client.post(
        "/api/interviewer-pools",
        json={"name": name, "shadows_required": shadows, "reverse_shadows_required": reverse},
    )
    assert made.status_code == 201, made.text
    return made.json()["id"]


def join(client, pool_id, user, stage="shadow"):
    added = client.post(f"/api/interviewer-pools/{pool_id}/members",
                        json={"user_id": user, "stage": stage})
    assert added.status_code == 201, added.text
    return added.json()


def schedule(client, application, panel, pool_id=None, hours_from_now=-3, invites=False):
    start = dt.datetime.now(dt.UTC) + dt.timedelta(hours=hours_from_now)
    return client.post(
        f"/api/applications/{application}/interviews",
        json={"kind": "technical", "title": "System design", "pool_id": pool_id,
              "scheduled_start": start.isoformat(),
              "scheduled_end": (start + dt.timedelta(hours=1)).isoformat(),
              "participant_user_ids": panel, "send_invites": invites},
    )


def member(detail, user):
    return next(m for m in detail["members"] if m["user_id"] == user)


def parts(response):
    """Each panel member's (role, training stage) on the newest interview."""
    rows = response.json()
    newest = rows[-1]
    return {p["user_id"]: (p["role"], p["training_stage"]) for p in newest["participants"]}


def test_a_trainee_shadows_then_leads_and_is_signed_off_at_each_step(http):
    client, db, data = http
    team = people(db, data, ("Quinn", "interviewer"), ("Tara", "interviewer"))
    application = apply(client, data)
    login(client, data)
    pool_id = pool(client)
    join(client, pool_id, team["Quinn"], "qualified")
    detail = join(client, pool_id, team["Tara"])
    assert [(m["full_name"], m["stage"]) for m in detail["members"]] == [
        ("Quinn Person", "qualified"), ("Tara Person", "shadow")
    ]
    assert (detail["qualified"], detail["in_training"]) == (1, 1)

    alone = schedule(client, application, [team["Tara"]], pool_id)
    assert alone.status_code == 422
    assert "qualified interviewer from the same pool" in alone.json()["detail"]

    shadowed = schedule(client, application, [team["Quinn"], team["Tara"]], pool_id)
    assert shadowed.status_code == 201, shadowed.text
    assert shadowed.json()[-1]["pool_name"] == "System design"
    assert parts(shadowed) == {
        team["Quinn"]: ("interviewer", None), team["Tara"]: ("shadow", "shadow")
    }
    tara = member(client.get(f"/api/interviewer-pools/{pool_id}").json(), team["Tara"])
    assert (tara["shadows"], tara["ready"], tara["next_stage"]) == (1, True, "reverse_shadow")

    moved = client.post(f"/api/interviewer-pools/{pool_id}/members/{team['Tara']}/advance",
                        json={})
    assert moved.status_code == 200, moved.text
    tara = member(moved.json(), team["Tara"])
    assert (tara["stage"], tara["shadows"], tara["ready"]) == ("reverse_shadow", 0, False)

    # Leading now: an interviewer like any other, with the stage beside them.
    led = schedule(client, application, [team["Quinn"], team["Tara"]], pool_id)
    assert parts(led)[team["Tara"]] == ("interviewer", "reverse_shadow")
    # An interview still to come does not count yet.
    upcoming = schedule(client, application, [team["Quinn"], team["Tara"]], pool_id,
                        hours_from_now=48)
    assert upcoming.status_code == 201
    tara = member(client.get(f"/api/interviewer-pools/{pool_id}").json(), team["Tara"])
    assert (tara["reverse_shadows"], tara["ready"]) == (1, True)

    done = client.post(f"/api/interviewer-pools/{pool_id}/members/{team['Tara']}/advance",
                       json={"note": "Ran a great session"})
    tara = member(done.json(), team["Tara"])
    assert tara["stage"] == "qualified" and tara["next_stage"] is None
    assert [(s["from_stage"], s["to_stage"], s["early"]) for s in tara["steps"]] == [
        (None, "shadow", False), ("shadow", "reverse_shadow", False),
        ("reverse_shadow", "qualified", False),
    ]
    again = client.post(f"/api/interviewer-pools/{pool_id}/members/{team['Tara']}/advance",
                        json={})
    assert again.status_code == 409

    # Moving someone on early needs a reason, and says it was early.
    team.update(people(db, data, ("Uma", "interviewer")))
    join(client, pool_id, team["Uma"])
    early = client.post(f"/api/interviewer-pools/{pool_id}/members/{team['Uma']}/advance",
                        json={})
    assert early.status_code == 422
    early = client.post(f"/api/interviewer-pools/{pool_id}/members/{team['Uma']}/advance",
                        json={"note": "Ran these interviews at her last company"})
    uma = member(early.json(), team["Uma"])
    assert uma["stage"] == "reverse_shadow" and uma["steps"][-1]["early"] is True


def test_suggestions_put_the_lightest_qualified_week_first_and_respect_limits(http):
    client, db, data = http
    team = people(db, data, ("Quinn", "recruiter"), ("Rae", "interviewer"), ("Sol", "interviewer"))
    application = apply(client, data)
    login(client, data)
    pool_id = pool(client, "Coding")
    for name in ("Quinn", "Rae"):
        join(client, pool_id, team[name], "qualified")
    join(client, pool_id, team["Sol"])

    # Quinn caps their own week; an administrator caps Rae's.
    sign_in_as(client, team["Quinn_email"])
    assert client.put("/api/account/interview-limit", json={"weekly_limit": 1}).json() == {
        "weekly_limit": 1
    }
    assert client.get("/api/account/interview-limit").json()["weekly_limit"] == 1
    assert client.put(f"/api/interviewer-limits/{team['Rae']}",
                      json={"weekly_limit": 4}).status_code == 403
    sign_in_as(client, data["email"])
    assert client.put(f"/api/interviewer-limits/{team['Rae']}",
                      json={"weekly_limit": 4}).status_code == 200
    assert client.put("/api/account/interview-limit", json={"weekly_limit": 0}).status_code == 422

    # Quinn already has one interview this week, on another job's panel or not.
    soon = schedule(client, application, [team["Quinn"]], hours_from_now=1)
    assert soon.status_code == 201, soon.text
    starts = (dt.datetime.now(dt.UTC) + dt.timedelta(hours=2)).isoformat()
    got = client.get(f"/api/interviewer-pools/{pool_id}/suggestions",
                     params={"starts_at": starts}).json()
    assert [(p["full_name"], p["interviews_that_week"], p["weekly_limit"], p["at_limit"])
            for p in got["people"]] == [
        ("Rae Person", 0, 4, False), ("Quinn Person", 1, 1, True), ("Sol Person", 0, None, False)
    ]
    week = dt.datetime.fromisoformat(got["week_start"])
    assert week.weekday() == 0 and (week.hour, week.minute) == (0, 0)

    # Anyone may read the suggestions, since anyone might schedule.
    sign_in_as(client, team["Sol_email"])
    assert client.get(f"/api/interviewer-pools/{pool_id}/suggestions").status_code == 200
    assert client.post("/api/interviewer-pools", json={"name": "Mine"}).status_code == 403


def test_pools_are_managed_by_recruiters_and_kept_once_used(http):
    client, db, data = http
    team = people(db, data, ("Vic", "recruiter"), ("Wen", "interviewer"), ("Xi", "interviewer"))
    application = apply(client, data)
    sign_in_as(client, team["Vic_email"])
    pool_id = pool(client, "Behavioural")
    assert client.post("/api/interviewer-pools", json={"name": "behavioural"}).status_code == 409
    join(client, pool_id, team["Vic"])
    join(client, pool_id, team["Wen"], "qualified")
    # Nobody signs off their own training.
    own = client.post(f"/api/interviewer-pools/{pool_id}/members/{team['Vic']}/advance",
                      json={"note": "Trust me"})
    assert own.status_code == 403

    login(client, data)
    used = schedule(client, application, [team["Wen"]], pool_id)
    assert used.status_code == 201
    assert client.delete(f"/api/interviewer-pools/{pool_id}").status_code == 409
    off = client.patch(f"/api/interviewer-pools/{pool_id}", json={"is_active": False})
    assert off.status_code == 200 and off.json()["is_active"] is False
    assert schedule(client, application, [team["Wen"]], pool_id).status_code == 422

    spare = pool(client, "Unused")
    assert client.delete(f"/api/interviewer-pools/{spare}").status_code == 204
    assert [p["name"] for p in client.get("/api/interviewer-pools").json()] == ["Behavioural"]


def test_changing_an_interviews_pool_changes_each_trainees_part(http):
    client, db, data = http
    team = people(db, data, ("Yan", "interviewer"), ("Zed", "interviewer"))
    application = apply(client, data)
    login(client, data)
    pool_id = pool(client, "Pairing")
    join(client, pool_id, team["Yan"], "qualified")
    join(client, pool_id, team["Zed"])

    plain = schedule(client, application, [team["Yan"], team["Zed"]], hours_from_now=24,
                     invites=True)
    interview = plain.json()[-1]["id"]
    assert parts(plain)[team["Zed"]] == ("interviewer", None)

    pooled = client.patch(f"/api/applications/{application}/interviews/{interview}",
                          json={"pool_id": pool_id})
    assert pooled.status_code == 200, pooled.text
    assert {p["user_id"]: p["role"] for p in pooled.json()[-1]["participants"]}[team["Zed"]] == (
        "shadow"
    )
    # A shadow sits in, so a shadow is invited too.
    invited = db.execute(
        "select email::text as email from interview_invite where interview_id = %s",
        (interview,),
    ).fetchall()
    assert f"zed-{data['slug']}@example.test" in {row["email"] for row in invited}

    cleared = client.patch(f"/api/applications/{application}/interviews/{interview}",
                           json={"pool_id": None})
    assert {p["user_id"]: (p["role"], p["training_stage"])
            for p in cleared.json()[-1]["participants"]}[team["Zed"]] == ("interviewer", None)
