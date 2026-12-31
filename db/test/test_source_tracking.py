"""Where each applicant came from: tracking links, campaign tags, boards (0082)."""

from __future__ import annotations

import psycopg
import pytest
from test_http import PASSWORD, add_member, login
from test_http import http as http

from ats.core.attribution import Arrival, board_for


def apply_with(client, data, email, arrival=None, job=None):
    body = {
        "first_name": "Sam",
        "last_name": "Source",
        "email": email,
        "consent_to_processing": True,
    }
    if arrival is not None:
        body["arrival"] = arrival
    response = client.post(
        f"/api/careers/{data['slug']}/jobs/{job or data['job']}/apply", json=body
    )
    assert response.status_code == 200, response.text
    return response.json()["application_id"]


def source_of(db, application):
    return db.execute(
        "select cs.name as application_source, ccs.name as candidate_source"
        "  from application a"
        "  join candidate c on c.id = a.candidate_id"
        "  left join candidate_source cs on cs.id = a.source_id"
        "  left join candidate_source ccs on ccs.id = c.source_id"
        " where a.id = %s",
        (application,),
    ).fetchone()


def sign_in_as(client, email):
    client.post("/api/auth/logout")
    client.cookies.clear()
    response = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text


@pytest.mark.parametrize(
    ("arrival", "board"),
    [
        ({"utm_source": "Indeed"}, "indeed"),
        ({"utm_source": "google_jobs_apply"}, "google_jobs"),
        ({"referrer_host": "uk.indeed.com"}, "indeed"),
        ({"referrer_host": "www.linkedin.com"}, "linkedin"),
        ({"referrer_host": "lnkd.in"}, "linkedin"),
        ({"referrer_host": "www.glassdoor.co.in"}, "glassdoor"),
        # A tag the team wrote beats the host the click left from.
        ({"utm_source": "newsletter", "referrer_host": "www.linkedin.com"}, None),
        # Look-alikes are not the board.
        ({"referrer_host": "notlinkedin.com"}, None),
        ({"referrer_host": "indeed.example.test"}, None),
        ({"referrer_host": "www.indeed.jobs"}, "indeed"),
        ({"referrer_host": "google.com"}, None),
        ({}, None),
    ],
)
def test_boards_are_recognised_only_when_named_plainly(arrival, board):
    assert board_for(Arrival(**arrival)) == board


def test_an_applicant_from_a_board_is_filed_under_it_with_the_tags_kept(http):
    client, db, data = http
    from_indeed = apply_with(
        client,
        data,
        "indeed.applicant@example.test",
        {"utm_source": "indeed", "utm_medium": "job_board", "referrer_host": "uk.indeed.com"},
    )
    assert dict(source_of(db, from_indeed)) == {
        "application_source": "Indeed",
        "candidate_source": "Indeed",
    }
    tags = db.execute(
        "select utm_source, utm_medium, referrer_host, tracking_link_id"
        " from application_attribution where application_id=%s",
        (from_indeed,),
    ).fetchone()
    assert dict(tags) == {
        "utm_source": "indeed",
        "utm_medium": "job_board",
        "referrer_host": "uk.indeed.com",
        "tracking_link_id": None,
    }
    source = db.execute(
        "select kind::text as kind from candidate_source where org_id=%s and name='Indeed'",
        (data["org"],),
    ).fetchone()
    assert source["kind"] == "job_board"

    from_linkedin = apply_with(
        client, data, "linkedin.applicant@example.test", {"referrer_host": "www.linkedin.com"}
    )
    assert source_of(db, from_linkedin)["application_source"] == "LinkedIn"

    # An unknown tag keeps the careers site as the source and adds no new one.
    newsletter = apply_with(
        client,
        data,
        "newsletter.applicant@example.test",
        {"utm_source": "October newsletter", "utm_campaign": "autumn-hiring"},
    )
    assert source_of(db, newsletter)["application_source"] == "Careers site"
    names = {
        r["name"]
        for r in db.execute(
            "select name from candidate_source where org_id=%s", (data["org"],)
        ).fetchall()
    }
    assert "October newsletter" not in names

    # Nothing seen on arrival: no attribution row at all.
    plain = apply_with(client, data, "plain.applicant@example.test")
    assert source_of(db, plain)["application_source"] == "Careers site"
    assert (
        db.execute(
            "select count(*) as n from application_attribution where application_id=%s", (plain,)
        ).fetchone()["n"]
        == 0
    )

    # Applying again to the same role does not rewrite where they first came from.
    again = apply_with(
        client, data, "indeed.applicant@example.test", {"referrer_host": "www.linkedin.com"}
    )
    assert again == from_indeed
    assert source_of(db, from_indeed)["application_source"] == "Indeed"

    login(client, data)
    report = client.get("/api/analytics?days=30").json()
    sources = {row["source"]: row for row in report["sources"]}
    assert sources["Indeed"]["applications"] == 1
    assert sources["Careers site"]["applications"] == 2
    assert [(c["campaign"], c["source"], c["tracking_link"]) for c in report["campaigns"]] == [
        ("autumn-hiring", "Careers site", False)
    ]


def test_a_tracking_link_counts_visits_and_the_applications_it_brings(http):
    client, db, data = http
    login(client, data)
    made = client.post(
        "/api/tracking-links",
        json={
            "job_id": str(data["job"]),
            "label": "  LinkedIn   post, October ",
            "board": "linkedin",
            "campaign": "autumn",
        },
    )
    assert made.status_code == 201, made.text
    [link] = made.json()["links"]
    assert (link["label"], link["source"], link["campaign"]) == (
        "LinkedIn post, October",
        "LinkedIn",
        "autumn",
    )
    assert made.json()["can_manage"] is True
    prefix = f"https://ats.example.test/careers/{data['slug']}/jobs/{data['job']}?src="
    assert link["url"].startswith(prefix)
    code = link["url"][len(prefix) :]

    referral = db.execute(
        "select id from candidate_source where org_id=%s and name='Employee referral'",
        (data["org"],),
    ).fetchone()["id"]
    site_wide = client.post(
        "/api/tracking-links",
        json={"label": "Campus fair", "source_id": str(referral)},
    )
    assert site_wide.status_code == 201
    assert site_wide.json()["links"][0]["url"].startswith(
        f"https://ats.example.test/careers/{data['slug']}?src="
    )
    assert client.post("/api/tracking-links", json={"label": "No source"}).status_code == 422

    client.post("/api/auth/logout")
    client.cookies.clear()
    for _ in range(2):
        assert (
            client.post(f"/api/careers/{data['slug']}/visits", json={"link": code}).status_code
            == 204
        )
    assert (
        client.post(f"/api/careers/{data['slug']}/visits", json={"link": "bad code!"}).status_code
        == 422
    )
    # The link outranks a board the visitor also passed through.
    application = apply_with(
        client,
        data,
        "linked.applicant@example.test",
        {"link": code, "utm_source": "indeed", "referrer_host": "uk.indeed.com"},
    )
    assert source_of(db, application)["application_source"] == "LinkedIn"

    login(client, data)
    [listed] = client.get(f"/api/tracking-links?job_id={data['job']}").json()["links"]
    assert (listed["visits"], listed["applications"], listed["hires"]) == (2, 1, 0)
    report = client.get("/api/analytics?days=30").json()
    assert [
        (c["campaign"], c["source"], c["tracking_link"], c["applications"])
        for c in report["campaigns"]
    ] == [("LinkedIn post, October", "LinkedIn", True, 1)]
    candidate = db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]
    [row] = client.get(f"/api/candidates/{candidate}/profile").json()["applications"]
    assert (row["source"], row["campaign"]) == ("LinkedIn", "LinkedIn post, October")

    # Retired: off the list, but the link still works and still counts.
    retired = client.patch(f"/api/tracking-links/{listed['id']}", json={"retired": True})
    assert retired.status_code == 200 and retired.json()["links"] == []
    with_retired = client.get(f"/api/tracking-links?job_id={data['job']}&retired=true").json()
    assert with_retired["links"][0]["retired_at"] is not None
    client.post("/api/auth/logout")
    client.cookies.clear()
    later = apply_with(client, data, "late.applicant@example.test", {"link": code})
    assert source_of(db, later)["application_source"] == "LinkedIn"

    login(client, data)
    renamed = client.patch(
        f"/api/tracking-links/{listed['id']}", json={"retired": False, "campaign": None}
    ).json()["links"][0]
    assert (renamed["campaign"], renamed["applications"]) == (None, 2)
    audit = db.execute(
        "select count(*) as n from audit_log where org_id=%s and entity_type='tracking_link'",
        (data["org"],),
    ).fetchone()["n"]
    # Two links made and three changes; visits have nobody behind them.
    assert audit == 4


def test_links_follow_who_manages_the_job_and_the_site(http):
    client, db, data = http
    org = data["org"]
    for role in ("recruiter", "hiring_manager", "interviewer"):
        add_member(db, org, role, f"{role}-{data['slug']}@example.test", role.title())
    referral = str(
        db.execute(
            "select id from candidate_source where org_id=%s and name='Employee referral'", (org,)
        ).fetchone()["id"]
    )
    job_link = {"job_id": str(data["job"]), "label": "Post", "source_id": referral}

    sign_in_as(client, f"interviewer-{data['slug']}@example.test")
    assert client.post("/api/tracking-links", json=job_link).status_code == 403

    # A recruiter not on the job cannot see it, but may link to the whole site.
    sign_in_as(client, f"recruiter-{data['slug']}@example.test")
    assert client.get(f"/api/tracking-links?job_id={data['job']}").status_code == 404
    assert client.post("/api/tracking-links", json=job_link).status_code == 403
    site = client.post("/api/tracking-links", json={"label": "Fair", "source_id": referral})
    assert site.status_code == 201

    # A hiring manager on the job may link to it, but not to the whole site.
    manager = db.execute(
        "select id from app_user where email=%s", (f"hiring_manager-{data['slug']}@example.test",)
    ).fetchone()["id"]
    db.execute(
        "insert into job_team_member(org_id,job_id,user_id,role) values(%s,%s,%s,'hiring_manager')",
        (org, data["job"], manager),
    )
    sign_in_as(client, f"hiring_manager-{data['slug']}@example.test")
    assert client.post("/api/tracking-links", json=job_link).status_code == 201
    listed = client.get("/api/tracking-links").json()
    assert listed["can_manage"] is False and [link["label"] for link in listed["links"]] == ["Fair"]
    assert (
        client.post(
            "/api/tracking-links", json={"label": "Mine", "source_id": referral}
        ).status_code
        == 403
    )
    fair = listed["links"][0]["id"]
    assert client.patch(f"/api/tracking-links/{fair}", json={"label": "Taken"}).status_code == 403


def test_a_member_cannot_make_sources_in_another_organization(http):
    client, db, data = http
    other = db.execute(
        "insert into organization(name,slug) values('Other','other-' || %s) returning id",
        (data["slug"],),
    ).fetchone()["id"]

    def as_member(target):
        # As the application's role and a member of the test organization, in a
        # transaction that ends with the call.
        with db.transaction():
            db.execute("set local role ats_app")
            db.execute(
                "select set_config('ats.org_id', %s, true), set_config('ats.user_id', %s, true)",
                (str(data["org"]), str(data["user"])),
            )
            return db.execute("select job_board_source(%s, 'indeed') as id", (target,)).fetchone()

    # Their own organization works, so the refusal below is the guard's.
    assert as_member(data["org"])["id"] is not None
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="Not this organization"):
        as_member(other)
