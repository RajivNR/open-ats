"""The Interviews page's list: coming up, feedback owed, held, and still to schedule."""

from __future__ import annotations

from test_http import PASSWORD, add_member, login
from test_http import http as http
from test_overview import apply_as, book


def ids(body):
    return [item["interview_id"] for item in body["items"]]


def test_each_view_lists_the_whole_of_what_overview_samples(http):
    client, db, data = http
    una = apply_as(client, data, "Una", "una.list@example.test")
    owen = apply_as(client, data, "Owen", "owen.list@example.test")
    colleague = add_member(db, data["org"], "recruiter", f"rae-{data['slug']}@example.test", "Rae")

    soon = book(db, data, una, data["user"], when="2 days")
    later = book(db, data, una, data["user"], when="20 days")
    theirs = book(db, data, una, colleague, when="1 day")
    held = book(db, data, owen, data["user"], when="-2 days")
    older = book(db, data, owen, data["user"], when="-5 days")
    submitted = book(db, data, owen, data["user"], when="-3 days")
    # On the panel of a held interview, but as the organizer: owes nothing.
    organized = book(db, data, owen, data["user"], when="-4 days", role="organizer")
    cancelled = book(db, data, una, data["user"], when="1 day", status="cancelled")
    unscheduled = db.execute(
        "insert into interview (org_id, application_id, kind, title, status)"
        " values (%s,%s,'onsite','Onsite','unscheduled') returning id",
        (data["org"], una),
    ).fetchone()["id"]
    db.execute(
        "insert into interview_participant (org_id, interview_id, user_id, role)"
        " values (%s,%s,%s,'interviewer'), (%s,%s,%s,'interviewer')",
        (data["org"], held, colleague, data["org"], unscheduled, data["user"]),
    )
    db.execute(
        "insert into scorecard (org_id, application_id, interview_id, template_id,"
        " submitted_by, submitted_at, overall)"
        " select %s,%s,%s, t.id, %s, now(), 'yes' from scorecard_template t"
        " where t.org_id = %s order by t.created_at limit 1",
        (data["org"], owen, submitted, data["user"], data["org"]),
    )

    login(client, data)
    mine = client.get("/api/interviews").json()
    assert mine["view"] == "upcoming" and ids(mine) == [str(soon), str(later)]
    assert mine["counts"] == {
        "upcoming": 2, "feedback": 2, "past": 5, "unscheduled": 1, "awaiting_feedback": 2
    }
    assert mine["items"][0]["candidate_name"] == "Una Tester" and mine["items"][0]["mine"]

    everyone = client.get("/api/interviews?who=everyone").json()
    assert ids(everyone) == [str(theirs), str(soon), str(later)]
    assert [item["mine"] for item in everyone["items"]] == [False, True, True]

    owed = client.get("/api/interviews?view=feedback").json()
    assert ids(owed) == [str(held), str(older)] and owed["total"] == 2
    assert all(item["feedback_owed"] for item in owed["items"])
    # The panel says who has sent theirs.
    seats = {seat["name"]: seat["submitted"] for seat in owed["items"][0]["panel"]}
    assert seats == {"Owner": False, "Rae": False}

    past = client.get("/api/interviews?view=past").json()
    assert ids(past) == [str(cancelled), str(held), str(submitted), str(organized), str(older)]
    flags = {item["interview_id"]: item["feedback_owed"] for item in past["items"]}
    assert flags[str(submitted)] is False and flags[str(organized)] is False
    assert flags[str(held)] is True

    # Who the team is waiting on, oldest first: a scorecard in, or nobody to
    # interview (only an organizer), and there is nothing to wait for.
    waiting = client.get("/api/interviews?view=awaiting_feedback&who=everyone").json()
    assert ids(waiting) == [str(older), str(held)] and waiting["total"] == 2

    todo = client.get("/api/interviews?view=unscheduled").json()
    assert ids(todo) == [str(unscheduled)] and todo["items"][0]["starts_at"] is None

    paged = client.get("/api/interviews?view=past&limit=2&offset=2").json()
    assert ids(paged) == [str(submitted), str(organized)] and paged["total"] == 5

    other_job = db.execute(
        "insert into job (org_id, reference, title, status, created_by)"
        " values (%s,'OTHER','Designer','open',%s) returning id",
        (data["org"], data["user"]),
    ).fetchone()["id"]
    assert client.get(f"/api/interviews?job_id={other_job}").json()["counts"] == {
        "upcoming": 0,
        "feedback": 0,
        "past": 0,
        "unscheduled": 0,
        "awaiting_feedback": 0,
    }


def test_an_interviewer_sees_their_own_by_default_and_never_another_jobs(http):
    client, db, data = http
    application = apply_as(client, data, "Vic", "vic.list@example.test")
    email = f"ivan-{data['slug']}@example.test"
    ivan = add_member(db, data["org"], "interviewer", email, "Ivan")
    db.execute(
        "insert into job_team_member (org_id, job_id, user_id, role)"
        " values (%s,%s,%s,'interviewer')",
        (data["org"], data["job"], ivan),
    )
    colleagues = book(db, data, application, data["user"], when="1 day")
    his = book(db, data, application, ivan, when="2 days")
    # A job he is not on, and not booked for: row security hides it whatever he
    # asks for. (Being booked to interview for a job puts him on its team: 0084.)
    other_job = db.execute(
        "insert into job (org_id, reference, title, status, created_by)"
        " values (%s,'HIDDEN','Secret','open',%s) returning id",
        (data["org"], data["user"]),
    ).fetchone()["id"]
    hidden = db.execute(
        "insert into application (org_id, candidate_id, job_id)"
        " select org_id, candidate_id, %s from application where id = %s returning id",
        (other_job, application),
    ).fetchone()["id"]
    book(db, data, hidden, data["user"], when="3 days")

    client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert ids(client.get("/api/interviews").json()) == [str(his)]
    assert ids(client.get("/api/interviews?who=everyone").json()) == [str(colleagues), str(his)]


def test_interview_underway_stays_visible_until_its_end(http):
    client, db, data = http
    application = apply_as(client, data, "Lena", "lena.live@example.test")
    live = book(db, data, application, data["user"], when="-30 minutes")
    no_end = book(db, data, application, data["user"], when="-20 minutes")
    db.execute("update interview set scheduled_end = null where id = %s", (no_end,))

    login(client, data)
    upcoming = client.get("/api/interviews").json()
    assert ids(upcoming) == [str(live), str(no_end)]
    assert upcoming["counts"]["upcoming"] == 2
    assert upcoming["counts"]["feedback"] == 0
    assert ids(client.get("/api/interviews?view=past").json()) == []
    assert ids(client.get("/api/interviews?view=feedback").json()) == []
