"""Indeed and LinkedIn XML feeds (0082)."""

from __future__ import annotations

import datetime as dt
import xml.etree.ElementTree as ET

from test_http import PASSWORD, add_member, login
from test_http import http as http

from ats.core.job_feeds import (
    FeedJob,
    FeedPlace,
    indeed_feed,
    linkedin_description,
    linkedin_feed,
    naukri_feed,
)

POSTED = dt.datetime(2026, 9, 30, 9, 15, tzinfo=dt.UTC)
LONG_BODY = (
    "## About the role\n\nYou will build the hiring tools our recruiters use every day, "
    "working closely with the people who use them.\n\n"
    "## What you'll do\n1. Ship features\n2. Fix what breaks\n\n"
    "Read [our handbook](https://example.test/handbook) first."
)


def job(**changes) -> FeedJob:
    values = dict(
        job_id="0190f3b0-0000-7000-8000-000000000001",
        title="Platform Engineer",
        reference="ENG-7",
        employment_type="full_time",
        is_remote=False,
        body_md=LONG_BODY,
        published_at=POSTED,
        places=[FeedPlace("London", "England", "GB")],
        salary_min=60000,
        salary_max=75000,
        salary_currency="GBP",
        salary_interval="year",
    )
    values.update(changes)
    return FeedJob(**values)


def jobs_in(xml: str) -> list[dict[str, str]]:
    root = ET.fromstring(xml.encode("utf-8"))
    return [{child.tag: (child.text or "") for child in entry} for entry in root.iter("job")]


def test_indeed_feed_lists_each_place_with_what_indeed_requires():
    two_places = job(
        # Text that would end a CDATA section early must survive intact.
        title="Engineer ]]> <Platform>",
        places=[FeedPlace("London", "England", "GB"), FeedPlace("Leeds", None, "GB")],
    )
    remote = job(
        job_id="0190f3b0-0000-7000-8000-000000000002",
        is_remote=True,
        places=[FeedPlace(None, None, "IN")],
        employment_type="apprenticeship",
        salary_min=None,
        salary_max=None,
        salary_currency=None,
        salary_interval=None,
    )
    nowhere = job(job_id="0190f3b0-0000-7000-8000-000000000003", places=[])
    no_city = job(
        job_id="0190f3b0-0000-7000-8000-000000000004", places=[FeedPlace(None, None, "GB")]
    )
    feed = indeed_feed(
        [two_places, remote, nowhere, no_city],
        base="https://jobs.example.test/",
        slug="acme",
        company="Acme",
        contact_email="talent@acme.test",
    )
    entries = jobs_in(feed.xml)
    assert feed.included == 3 == len(entries)
    london, leeds, anywhere = entries
    # One entry per place, sharing the requisition.
    assert (london["referencenumber"], leeds["referencenumber"]) == (
        two_places.job_id + "-1",
        two_places.job_id + "-2",
    )
    assert london["requisitionid"] == leeds["requisitionid"] == "ENG-7"
    assert london["title"] == "Engineer ]]> <Platform>"
    assert (london["city"], london["state"], london["country"]) == ("London", "England", "GB")
    assert london["date"] == "2026-09-30T09:15:00Z"
    assert london["url"] == (
        "https://jobs.example.test/careers/acme/jobs/"
        f"{two_places.job_id}?utm_source=indeed&utm_medium=job_board"
    )
    assert (london["company"], london["email"]) == ("Acme", "talent@acme.test")
    assert (london["salary"], london["jobtype"]) == ("GBP 60000 - 75000 per year", "fulltime")
    assert "<h3>About the role</h3>" in london["description"]
    assert (anywhere["remotetype"], anywhere["city"], anywhere["country"]) == (
        "Fully remote",
        "",
        "IN",
    )
    assert anywhere["referencenumber"] == remote.job_id
    assert "salary" not in anywhere and "jobtype" not in anywhere
    assert [(s.job_id, s.reason) for s in feed.skipped] == [
        (nowhere.job_id, "It has no place with a country."),
        (no_city.job_id, "It has no place with a city, which Indeed needs."),
    ]


def test_linkedin_feed_uses_its_fields_tags_and_minimum_length():
    many = job(places=[FeedPlace(f"City {n}", None, "DE") for n in range(9)])
    remote = job(
        job_id="0190f3b0-0000-7000-8000-000000000002",
        is_remote=True,
        places=[FeedPlace("Pune", "Maharashtra", "IN")],
        employment_type="temporary",
    )
    short = job(job_id="0190f3b0-0000-7000-8000-000000000003", body_md="Build things.")
    feed = linkedin_feed(
        [job(), many, remote, short],
        base="https://jobs.example.test",
        slug="acme",
        company="Acme",
        company_id="123456",
        poster_email="talent@acme.test",
        built_at=POSTED,
    )
    root = ET.fromstring(feed.xml.encode("utf-8"))
    assert root.findtext("lastBuildDate") == "Wed, 30 Sep 2026 09:15:00 GMT"
    assert root.findtext("expectedJobCount") == "3"
    first = root.findall("job")[0]
    assert first.findtext("partnerJobId") == job().job_id
    assert first.findtext("companyId") == "123456"
    assert first.findtext("posterEmail") == "talent@acme.test"
    assert first.findtext("applyUrl").endswith("?utm_source=linkedin&utm_medium=job_board")
    assert (first.findtext("location"), first.findtext("city"), first.findtext("country")) == (
        "London, England, GB",
        "London",
        "GB",
    )
    assert (first.findtext("workplaceTypes"), first.findtext("jobtype")) == ("On-site", "FULL_TIME")
    assert first.findtext("listDate") == "09/30/2026"
    salary = first.find("salaries/salary")
    assert (
        salary.findtext("lowEnd/amount"),
        salary.findtext("highEnd/amount"),
        salary.findtext("highEnd/currencyCode"),
        salary.findtext("period"),
        salary.findtext("type"),
    ) == ("60000", "75000", "GBP", "YEARLY", "BASE_SALARY")
    # At most seven alternate locations.
    assert len(root.findall("job")[1].findall("alternateLocations/alternateLocation")) == 7
    remote_job = root.findall("job")[2]
    assert (
        remote_job.findtext("workplaceTypes"),
        remote_job.findtext("location"),
        remote_job.findtext("city"),
        remote_job.findtext("jobtype"),
    ) == ("Remote", "IN", None, "CONTRACT")
    assert [s.job_id for s in feed.skipped] == [short.job_id]
    assert "under 100 characters" in feed.skipped[0].reason


def test_linkedin_description_keeps_to_the_tags_linkedin_reads():
    html = linkedin_description(LONG_BODY)
    assert "<p><strong>About the role</strong></p>" in html
    assert "<ul><li>Ship features</li><li>Fix what breaks</li></ul>" in html
    assert "our handbook (https://example.test/handbook)" in html
    for tag in ("<h2", "<h3", "<ol", "<a "):
        assert tag not in html


def place_job(db, data, city="London", country="GB"):
    location = db.execute(
        "insert into location(org_id,name,city,region,country_code) values(%s,%s,%s,'England',%s)"
        " returning id",
        (data["org"], f"{city} office", city, country),
    ).fetchone()["id"]
    db.execute(
        "insert into job_location(org_id,job_id,location_id) values(%s,%s,%s)",
        (data["org"], data["job"], location),
    )
    db.execute("update job_posting set body_md=%s where job_id=%s", (LONG_BODY, data["job"]))


def test_a_feed_answers_only_while_an_administrator_has_it_switched_on(http):
    client, db, data = http
    db.execute("update job_posting set published_at=now() where job_id=%s", (data["job"],))
    feed_path = f"/api/careers/{data['slug']}/feeds/indeed.xml"
    assert client.get(feed_path).status_code == 404

    login(client, data)
    setup = client.get("/api/integrations/job-boards").json()["boards"]
    indeed = next(b for b in setup if b["board"] == "indeed")
    assert indeed["enabled"] is False
    assert indeed["feed_url"] == f"https://ats.example.test{feed_path}"
    # The fixture's job has no place yet, so the board would refuse it.
    assert indeed["included"] == 0
    assert indeed["skipped"][0]["reason"] == "It has no place with a country."

    refused = client.put("/api/integrations/job-boards/indeed", json={"enabled": True})
    assert refused.status_code == 422
    refused = client.put(
        "/api/integrations/job-boards/linkedin",
        json={"enabled": True, "contact_email": "talent@example.test"},
    )
    assert refused.status_code == 422
    assert "company id" in refused.json()["detail"]
    refused = client.put(
        "/api/integrations/job-boards/linkedin",
        json={"enabled": True, "contact_email": "talent@example.test", "linkedin_company_id": "x1"},
    )
    assert refused.status_code == 422

    place_job(db, data)
    saved = client.put(
        "/api/integrations/job-boards/indeed",
        json={"enabled": True, "contact_email": "talent@example.test"},
    )
    assert saved.status_code == 200, saved.text
    indeed = next(b for b in saved.json()["boards"] if b["board"] == "indeed")
    assert (indeed["enabled"], indeed["included"], indeed["skipped"]) == (True, 1, [])
    status = client.get("/api/integrations/status").json()["job_boards"]
    assert (status["indeed_feed"], status["linkedin_feed"]) == (True, False)

    client.post("/api/auth/logout")
    client.cookies.clear()
    served = client.get(feed_path)
    assert served.status_code == 200
    assert served.headers["content-type"].startswith("application/xml")
    [entry] = jobs_in(served.text)
    assert (entry["title"], entry["city"], entry["email"]) == (
        "Engineer",
        "London",
        "talent@example.test",
    )
    assert entry["url"] == (
        f"https://ats.example.test/careers/{data['slug']}/jobs/{data['job']}"
        "?utm_source=indeed&utm_medium=job_board"
    )
    # LinkedIn's feed is a separate switch, still off.
    assert client.get(f"/api/careers/{data['slug']}/feeds/linkedin.xml").status_code == 404
    assert client.get(f"/api/careers/{data['slug']}/feeds/monster.xml").status_code == 422

    login(client, data)
    client.put(
        "/api/integrations/job-boards/indeed",
        json={"enabled": False, "contact_email": "talent@example.test"},
    )
    client.post("/api/auth/logout")
    client.cookies.clear()
    assert client.get(feed_path).status_code == 404
    audit = db.execute(
        "select count(*) as n from audit_log where org_id=%s and entity_type='job_board_feed'",
        (data["org"],),
    ).fetchone()["n"]
    assert audit == 2


def test_only_owners_and_administrators_set_up_feeds(http):
    client, db, data = http
    email = f"recruiter-{data['slug']}@example.test"
    add_member(db, data["org"], "recruiter", email)
    response = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200
    assert client.get("/api/integrations/job-boards").status_code == 403
    assert (
        client.put(
            "/api/integrations/job-boards/indeed",
            json={"enabled": True, "contact_email": "me@example.test"},
        ).status_code
        == 403
    )
    assert client.get("/api/integrations/status").status_code == 403


# ---------------------------------------------------------------------------
# Naukri (0122)
# ---------------------------------------------------------------------------


def naukri_openings(xml: str) -> list[ET.Element]:
    return list(ET.fromstring(xml.encode("utf-8")).iter("PositionOpening"))


def test_naukri_feed_carries_the_experience_range_and_annual_pay():
    bangalore = [FeedPlace("Bengaluru", "Karnataka", "IN")]
    ready = job(
        places=bangalore,
        salary_min=150000,
        salary_max=200000,
        salary_currency="INR",
        salary_interval="month",
        experience_min_years=3,
        experience_max_years=6,
    )
    no_range = job(job_id="j2", title="No range", places=bangalore)
    no_city = job(
        job_id="j3",
        title="No city",
        places=[FeedPlace(None, None, "IN")],
        experience_min_years=1,
        experience_max_years=2,
    )
    built = naukri_feed(
        [ready, no_range, no_city],
        base="https://ats.example.test",
        slug="acme",
        company="Acme & Co",
        contact_email="talent@acme.test",
    )
    assert built.included == 1
    assert [s.reason for s in built.skipped] == [
        "It has no experience range (years), which Naukri needs.",
        "It has no place with a city, which Naukri needs.",
    ]
    [opening] = naukri_openings(built.xml)
    assert opening.findtext("PositionProfile/PositionTitle") == "Platform Engineer"
    assert opening.findtext("PositionProfile/OrganizationName") == "Acme & Co"
    detail = opening.find("PositionProfile/PositionDetail")
    assert detail.findtext("PhysicalLocation/PostalAddress/Municipality") == "Bengaluru"
    assert detail.findtext("PositionClassification") == "Full Time"
    experience = detail.find("Competency/CompetencyEvidence/NumericValue")
    assert (experience.get("minValue"), experience.get("maxValue")) == ("3", "6")
    pay = detail.find("RemunerationPackage/BasePay")
    assert pay.get("currencyCode") == "INR"
    assert (pay.findtext("BasePayAmountMin"), pay.findtext("BasePayAmountMax")) == (
        "1800000",
        "2400000",
    )
    link = opening.findtext("PositionProfile/HowToApply/ApplicationMethod/InternetWebAddress")
    assert link.endswith("utm_source=naukri&utm_medium=job_board")


def test_naukri_and_foundit_applicants_are_counted_against_their_boards():
    from ats.core.attribution import Arrival, board_for

    assert board_for(Arrival(utm_source="Naukri")) == "naukri"
    assert board_for(Arrival(referrer_host="www.naukri.com")) == "naukri"
    assert board_for(Arrival(referrer_host="www.foundit.in")) == "foundit"
    assert board_for(Arrival(referrer_host="www.monsterindia.com")) == "foundit"
    assert board_for(Arrival(referrer_host="naukri.example.test")) is None


def test_a_job_gets_an_experience_range_and_then_reaches_the_naukri_feed(http):
    client, db, data = http
    db.execute("update job_posting set published_at=now() where job_id=%s", (data["job"],))
    place_job(db, data, city="Pune", country="IN")
    login(client, data)
    saved = client.put(
        "/api/integrations/job-boards/naukri",
        json={"enabled": True, "contact_email": "talent@example.test"},
    )
    assert saved.status_code == 200, saved.text
    naukri = next(b for b in saved.json()["boards"] if b["board"] == "naukri")
    assert naukri["included"] == 0 and "experience range" in naukri["skipped"][0]["reason"]

    backwards = client.patch(
        f"/api/jobs/{data['job']}", json={"experience_min_years": 8, "experience_max_years": 2}
    )
    assert backwards.status_code == 422 and "cannot be more" in backwards.text
    ranged = client.patch(
        f"/api/jobs/{data['job']}", json={"experience_min_years": 2, "experience_max_years": 5}
    )
    assert ranged.status_code == 200, ranged.text
    assert (ranged.json()["experience_min_years"], ranged.json()["experience_max_years"]) == (2, 5)

    client.cookies.clear()
    feed = client.get(f"/api/careers/{data['slug']}/feeds/naukri.xml")
    assert feed.status_code == 200 and feed.headers["content-type"].startswith("application/xml")
    [opening] = naukri_openings(feed.text)
    assert (
        opening.findtext(
            "PositionProfile/PositionDetail/PhysicalLocation/PostalAddress/Municipality"
        )
        == "Pune"
    )
