"""Add realistic test candidates and a few more jobs to the development organization.

    DATABASE_URL=postgres://... python db/seed_demo_people.py [--count 40]

Run db/seed_dev.py first; this adds to the organization it creates. It is kept
separate from that seed because the browser tests depend on the seed's small,
known set of people, and this one exists to make the product feel lived in:
enough people to search, filter, page through and review one at a time,
referrals from the team so the referral screens have something to show, and
some hires and interviews so the analytics have something to count.

Every person is invented and uses an address at demo.example.test, so they are
easy to tell apart from anyone real and easy to remove. The same --count always
produces the same people, and running it twice adds nobody twice. Like
seed_dev.py, it runs as the migrating user and must never touch production.
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import random
import sys
from typing import Any

import psycopg
from psycopg.rows import dict_row

Conn = psycopg.Connection[dict[str, Any]]

DOMAIN = "demo.example.test"
TODAY = dt.date.today()

FIRST_NAMES = [
    "Amara", "Bilal", "Chloe", "Dmitri", "Elena", "Farah", "Gabriel", "Hana", "Ines", "Jonah",
    "Keisha", "Luca", "Mei", "Nikhil", "Olivia", "Priya", "Quentin", "Rosa", "Samir", "Tomasz",
    "Uma", "Viktor", "Wen", "Ximena", "Yusuf", "Zara", "Aoife", "Bruno", "Carmen", "Daniel",
    "Esme", "Felix", "Grace", "Hugo", "Isla", "Jamal", "Kofi", "Leila", "Mateo", "Nadia",
    "Oscar", "Pooja", "Rafael", "Sofia", "Theo", "Valentina", "William", "Yara", "Zeynep", "Ananya",
]
LAST_NAMES = [
    "Okafor", "Haddad", "Martin", "Volkov", "Rossi", "Khan", "Silva", "Tanaka", "García", "Lewis",
    "Mensah", "Bianchi", "Chen", "Sharma", "Walsh", "Iyer", "Laurent", "Morales", "Aziz", "Nowak",
    "Patel", "Petrov", "Zhang", "Hernández", "Demir", "Ahmed", "Murphy", "Costa", "Ortiz", "Kim",
    "Clarke", "Fischer", "Nguyen", "Dubois", "Campbell", "Osei", "Asante", "Farouk", "Lopez",
    "Novak",
]
PLACES = [
    ("London", "England", "GB", "+44 7700 900"), ("Manchester", "England", "GB", "+44 7700 900"),
    ("Edinburgh", "Scotland", "GB", "+44 7700 900"), ("Dublin", None, "IE", "+353 85 000"),
    ("Berlin", None, "DE", "+49 1510 000"), ("Amsterdam", None, "NL", "+31 6 1000"),
    ("Lisbon", None, "PT", "+351 910 000"), ("Toronto", "Ontario", "CA", "+1 416 555 01"),
    ("New York", "New York", "US", "+1 212 555 01"),
    ("Bengaluru", "Karnataka", "IN", "+91 98000 0"),
]
COMPANIES = [
    "Northwind Analytics", "Blue Harbour Health", "Fernleaf Software", "Kestrel Payments",
    "Orbital Logistics", "Juniper Learning", "Copperline Energy", "Brightwater Retail",
    "Maple & Finch", "Tidewater Labs", "Lumen Mobility", "Granite Bank",
]
UNIVERSITIES = [
    "University of Manchester", "University of Edinburgh", "Trinity College Dublin",
    "Technical University of Munich", "University of Toronto", "Indian Institute of Science",
    "University of Amsterdam", "King's College London", "University of Lisbon", "Open University",
]

# Each family: the titles people hold (junior to senior, so careers only move
# up), their skills, and what they studied.
FAMILIES: dict[str, dict[str, Any]] = {
    "engineering": {
        "titles": ["Junior Software Engineer", "Software Engineer", "Senior Software Engineer",
                   "Staff Engineer"],
        "skills": ["Python", "Go", "PostgreSQL", "Kubernetes", "AWS", "TypeScript", "Kafka",
                   "Terraform", "Django", "FastAPI", "Redis", "GraphQL"],
        "degrees": [("BSc", "Computer Science"), ("MEng", "Software Engineering"),
                    ("BSc", "Mathematics")],
    },
    "data": {
        "titles": ["Data Analyst", "Analytics Engineer", "Data Engineer", "Senior Data Engineer"],
        "skills": ["SQL", "Python", "dbt", "Airflow", "Spark", "Snowflake", "Looker", "Pandas",
                   "Statistics", "BigQuery"],
        "degrees": [("MSc", "Data Science"), ("BSc", "Statistics"), ("BSc", "Physics")],
    },
    "design": {
        "titles": ["Junior Product Designer", "Product Designer", "Senior Product Designer",
                   "Lead Product Designer"],
        "skills": ["Figma", "User research", "Prototyping", "Design systems", "Accessibility",
                   "Usability testing", "Information architecture"],
        "degrees": [("BA", "Graphic Design"), ("MA", "Interaction Design"), ("BSc", "Psychology")],
    },
    "product": {
        "titles": ["Associate Product Manager", "Product Manager", "Senior Product Manager"],
        "skills": ["Roadmapping", "Discovery", "SQL", "Stakeholder management", "A/B testing",
                   "Analytics", "Writing specs"],
        "degrees": [("BA", "Economics"), ("MBA", "Business Administration"),
                    ("BSc", "Computer Science")],
    },
    "customer": {
        "titles": ["Support Specialist", "Account Manager", "Customer Success Manager"],
        "skills": ["Onboarding", "Salesforce", "Zendesk", "Renewals", "Customer training",
                   "Escalation handling", "SaaS"],
        "degrees": [("BA", "Business"), ("BA", "Communications"), ("BA", "Modern Languages")],
    },
}

# Extra jobs, so the careers site has something to search and filter.
JOBS: list[dict[str, Any]] = [
    {
        "reference": "DEMO-DATA-01", "title": "Data Engineer", "department": "Data",
        "family": "data", "remote": False, "city": "London", "country": "GB",
        "pay": (65000, 85000, "GBP"),
        "body": "# About the role\nHelp us turn messy operational data into something the "
                "whole company **trusts**.\n\n## What you'll do\n- Build and own our dbt "
                "models\n- Keep pipelines fast, tested and observable\n- Work closely with "
                "analysts and product teams\n\n## What we're looking for\n- Strong SQL and "
                "Python\n- Experience with a modern warehouse (Snowflake or BigQuery)\n- "
                "*Bonus:* Airflow or Dagster\n\n### How we hire\n1. A 30-minute call\n2. A "
                "short take-home task\n3. Meet the team",
    },
    {
        "reference": "DEMO-DES-01", "title": "Product Designer", "department": "Design",
        "family": "design", "remote": True, "city": None, "country": "GB",
        "pay": (55000, 70000, "GBP"),
        "body": "# About the role\nDesign calm, accessible tools for busy hiring teams.\n\n"
                "## What you'll do\n- Shape features from the first sketch to launch\n- "
                "Run lightweight research with real users\n- Look after our design "
                "system\n\n## What we're looking for\n- A portfolio that shows your "
                "thinking, not just the final pixels\n- Care for **accessibility**",
    },
    {
        "reference": "DEMO-PM-01", "title": "Product Manager", "department": "Product",
        "family": "product", "remote": False, "city": "Berlin", "country": "DE",
        "pay": (75000, 95000, "EUR"),
        "body": "# About the role\nOwn the candidate experience, from careers site to "
                "offer.\n\n## What you'll do\n- Talk to customers every week\n- Decide what "
                "we build next, and why\n- Measure whether it worked",
    },
    {
        "reference": "DEMO-CS-01", "title": "Customer Success Manager",
        "department": "Customer Success", "family": "customer", "remote": False,
        "city": "Dublin", "country": "IE", "pay": (45000, 55000, "EUR"),
        "body": "# About the role\nBe the person our customers call first.\n\n## What "
                "you'll do\n- Onboard new teams\n- Run quarterly reviews\n- Turn feedback "
                "into product improvements",
    },
]
BACKEND_REFERENCE = "ENG-001"  # created by seed_dev.py

# The same wording the referral form offers (web/src/api/referrals.ts).
RELATIONSHIPS = [
    "Worked together", "Managed them", "They managed me", "Studied together",
    "Know them professionally",
]
# Written to suit any role, since anyone can be referred for any job.
REFERRAL_NOTES = [
    "One of the most thorough people I have worked with.",
    "Ran a difficult project calmly, and made it look easy.",
    "Always the first to help a new joiner find their feet.",
    "Sharp, curious, and kind with it.",
    "Would hire again without a second thought.",
]

NOTES = [
    "Strong communicator; answered the scope questions clearly.",
    "Worth a second look for the senior role if this one does not fit.",
    "Asked good questions about how we run on-call.",
    "Relocation would take about three months.",
    "Portfolio is excellent; the case study on onboarding stood out.",
]


def slug(text: str) -> str:
    return "".join(c for c in text.lower().replace(" ", "-") if c.isalnum() or c == "-")


def one(conn: Conn, sql: str, params: tuple[Any, ...]) -> dict[str, Any]:
    row = conn.execute(sql, params).fetchone()
    assert row is not None, sql
    return row


def person_identity(index: int) -> tuple[str, str, str]:
    """Person number `index`: always the same name and address."""
    first = FIRST_NAMES[index % len(FIRST_NAMES)]
    last = LAST_NAMES[(index * 7) % len(LAST_NAMES)]
    return first, last, f"{slug(first)}.{slug(last)}.{index}@{DOMAIN}"


def ensure_referrals(conn: Conn, org_id: Any, count: int) -> int:
    """Have team members refer about three in ten of the people who applied.

    A separate pass from adding people, with its own generator per person, so
    it also reaches people added by an earlier run, and never refers anyone twice.
    """
    members = conn.execute(
        "select u.id from app_user u join membership m on m.user_id = u.id"
        " where m.org_id = %s and u.email like %s order by u.email",
        (org_id, "%@example.test"),
    ).fetchall()
    if not members:
        return 0
    added = 0
    for index in range(count):
        rng = random.Random(3026_000 + index)
        if rng.random() >= 0.3:
            continue
        first, last, email = person_identity(index)
        application = conn.execute(
            """
            select a.id, a.job_id, a.candidate_id, a.applied_at from application a
              join candidate_email e on e.candidate_id = a.candidate_id
             where e.org_id = %s and e.email = %s
             order by a.applied_at limit 1
            """,
            (org_id, email),
        ).fetchone()
        if application is None:
            continue
        referrer = rng.choice(members)
        if conn.execute(
            "select 1 from referral where candidate_id = %s and job_id = %s and referred_by = %s",
            (application["candidate_id"], application["job_id"], referrer["id"]),
        ).fetchone():
            continue
        conn.execute(
            """
            insert into referral (org_id, candidate_id, referred_by, relationship, note,
                                  job_id, application_id, candidate_name, candidate_agreed,
                                  created_at)
            values (%s,%s,%s,%s,%s,%s,%s,%s,true,%s)
            """,
            (org_id, application["candidate_id"], referrer["id"], rng.choice(RELATIONSHIPS),
             rng.choice(REFERRAL_NOTES), application["job_id"], application["id"],
             f"{first} {last}", application["applied_at"] - dt.timedelta(hours=2)),
        )
        added += 1
    return added


def ensure_interviews(conn: Conn, org_id: Any, user_id: Any, count: int) -> int:
    """Book interviews for people who reached the screen and interview stages.

    A phone screen for most people who reached screening, and a technical,
    panel, on-site or culture interview for everyone who reached the interview
    stage, a day or three after they got there. Past ones are completed, later
    ones scheduled, and about one in ten was cancelled. A separate pass with its
    own generator per person, and never a second interview for the same stage.
    """
    booked = 0
    now = dt.datetime.now(dt.UTC)
    for index in range(count):
        rng = random.Random(5026_000 + index)
        _, _, email = person_identity(index)
        reached = conn.execute(
            """
            select a.id as application_id, s.id as stage_id, s.kind::text as kind, e.entered_at
              from application a
              join candidate_email ce on ce.candidate_id = a.candidate_id
              join application_stage_entry e on e.application_id = a.id
              join job_stage s on s.id = e.job_stage_id
             where ce.org_id = %s and ce.email = %s and s.kind in ('screen', 'interview')
             order by e.entered_at
            """,
            (org_id, email),
        ).fetchall()
        for stage in reached:
            if stage["kind"] == "screen" and rng.random() >= 0.8:
                continue
            if conn.execute(
                "select 1 from interview where application_id = %s and job_stage_id = %s",
                (stage["application_id"], stage["stage_id"]),
            ).fetchone():
                continue
            kind = "phone_screen" if stage["kind"] == "screen" else rng.choice(
                ["technical", "panel", "onsite", "culture"]
            )
            day = stage["entered_at"] + dt.timedelta(days=rng.randint(1, 3))
            start = day.replace(hour=rng.choice([9, 11, 14, 16]), minute=0, second=0, microsecond=0)
            status = (
                "cancelled" if rng.random() < 0.1 else "completed" if start < now else "scheduled"
            )
            conn.execute(
                """
                insert into interview (org_id, application_id, job_stage_id, kind, title, status,
                                       scheduled_start, scheduled_end, timezone, video_url,
                                       created_by, cancelled_reason)
                values (%s,%s,%s,%s,%s,%s,%s,%s,'UTC',%s,%s,%s)
                """,
                (org_id, stage["application_id"], stage["stage_id"], kind,
                 kind.replace("_", " ").capitalize() + (" call" if kind == "phone_screen"
                                                        else " interview"),
                 status, start, start + dt.timedelta(minutes=45 if kind == "phone_screen" else 60),
                 f"https://meet.{DOMAIN}/{rng.randint(100000, 999999)}", user_id,
                 "Candidate asked to move it" if status == "cancelled" else None),
            )
            booked += 1
    return booked


def ensure_panels(conn: Conn, org_id: Any) -> int:
    """Put the demo team on the demo interviews that have nobody on them.

    The recruiter organizes, the interviewer interviews, and the hiring manager
    joins panels and on-sites, so each role has interviews to prepare for and
    feedback to give. Interviews that already have people are left alone.
    """
    added = conn.execute(
        """
        insert into interview_participant (org_id, interview_id, user_id, role, response)
        select i.org_id, i.id, u.id, t.role::participant_role, 'accepted'
          from interview i
          join application a on a.id = i.application_id
          join candidate_email ce on ce.candidate_id = a.candidate_id and ce.email like %s
          cross join (values ('recruiter@example.test', 'organizer', false),
                             ('interviewer@example.test', 'interviewer', false),
                             ('hiring.manager@example.test', 'interviewer', true))
                  as t(email, role, panels_only)
          join app_user u on u.email = t.email
         where i.org_id = %s
           and not exists (select 1 from interview_participant p where p.interview_id = i.id)
           and (not t.panels_only or i.kind in ('panel', 'onsite'))
        on conflict (interview_id, user_id) do nothing
        """,
        (f"%@{DOMAIN}", org_id),
    )
    return added.rowcount


POOLS = [
    ("Future engineering leads", "Strong engineers and data people to call first for senior roles.",
     "select c.id from candidate c where c.current_title ~* 'engineer|data|analyst'"),
    ("Strong candidates for later",
     "People we turned down this time but would like to hear from again.",
     "select distinct a.candidate_id from application a where a.status = 'rejected'"),
    ("Design and product talent", "Designers and product people for when those teams grow.",
     "select c.id from candidate c where c.current_title ~* 'design|product'"),
]


def ensure_talent_pools(conn: Conn, org_id: Any, user_id: Any, count: int) -> tuple[int, int]:
    """Have about four in ten demo people agree to be kept on file, and fill three pools.

    Pools only take people who agreed, which the database enforces, so consent
    is recorded first, the way the careers site's "keep me on file" box does.
    """
    agreed = 0
    for index in range(count):
        rng = random.Random(6026_000 + index)
        if rng.random() >= 0.4:
            continue
        _, _, email = person_identity(index)
        person = conn.execute(
            "select candidate_id from candidate_email where org_id=%s and email=%s",
            (org_id, email),
        ).fetchone()
        if person is None or conn.execute(
            "select 1 from consent_record where candidate_id=%s and purpose='talent_pool'",
            (person["candidate_id"],),
        ).fetchone():
            continue
        conn.execute(
            "insert into consent_record (org_id, candidate_id, purpose, granted, captured_via)"
            " values (%s,%s,'talent_pool',true,'careers_site')",
            (org_id, person["candidate_id"]),
        )
        agreed += 1
    added = 0
    for name, description, who in POOLS:
        pool = one(
            conn,
            "insert into talent_pool (org_id, name, description, created_by) values (%s,%s,%s,%s)"
            " on conflict (org_id, name) do update set description = excluded.description"
            " returning id",
            (org_id, name, description, user_id),
        )
        added += conn.execute(
            f"""
            insert into talent_pool_member (org_id, pool_id, candidate_id, added_by)
            select %s, %s, c.id, %s from ({who}) as c(id)
              join candidate_email e on e.candidate_id = c.id and e.email like %s
             where has_consent(c.id, 'talent_pool')
            on conflict (pool_id, candidate_id) do nothing
            """,
            (org_id, pool["id"], user_id, f"%@{DOMAIN}"),
        ).rowcount
    return agreed, added


def ensure_hires(conn: Conn, org_id: Any, user_id: Any, count: int) -> int:
    """Hire about half of the people waiting at the offer stage.

    Like referrals, a separate pass with its own generator per person, so it
    reaches people from earlier runs and a hired person is never hired twice.
    """
    hired = 0
    now = dt.datetime.now(dt.UTC)
    for index in range(count):
        rng = random.Random(4026_000 + index)
        if rng.random() >= 0.5:
            continue
        _, _, email = person_identity(index)
        waiting = conn.execute(
            """
            select a.id, e.entered_at,
                   (select h.id from job_stage h where h.job_id = a.job_id and h.kind = 'hired'
                     order by h.position limit 1) as hired_stage
              from application a
              join candidate_email ce on ce.candidate_id = a.candidate_id
              join application_stage_entry e on e.application_id = a.id and e.exited_at is null
              join job_stage s on s.id = e.job_stage_id
             where ce.org_id = %s and ce.email = %s and a.status = 'active' and s.kind = 'offer'
            """,
            (org_id, email),
        ).fetchone()
        if waiting is None or waiting["hired_stage"] is None:
            continue
        # Moving to the hired stage is recorded as a hire.
        conn.execute(
            "insert into decision (org_id, application_id, decision_type, to_stage_id,"
            " actor_kind, actor_user_id, occurred_at) values (%s,%s,'advance',%s,'user',%s,%s)",
            (org_id, waiting["id"], waiting["hired_stage"], user_id,
             min(waiting["entered_at"] + dt.timedelta(days=rng.randint(2, 6)), now)),
        )
        hired += 1
    return hired


def ensure_jobs(conn: Conn, org_id: Any, user_id: Any) -> dict[str, dict[str, Any]]:
    """The demo jobs, created and published if missing. Keyed by family."""
    channel = conn.execute(
        "select id from posting_channel where org_id = %s and kind = 'careers_site' limit 1",
        (org_id,),
    ).fetchone()
    jobs: dict[str, dict[str, Any]] = {}
    for spec in JOBS:
        department = one(
            conn,
            "insert into department (org_id, name) values (%s,%s)"
            " on conflict (org_id, name) do update set name = excluded.name returning id",
            (org_id, spec["department"]),
        )
        low, high, currency = spec["pay"]
        job = one(
            conn,
            """
            insert into job (org_id, reference, title, status, department_id, created_by,
                             opened_at, employment_type, is_remote, salary_min, salary_max,
                             salary_currency, salary_interval, description_md)
            values (%s,%s,%s,'open',%s,%s, now() - interval '20 days','full_time',%s,%s,%s,
                    %s,'year',%s)
            on conflict (org_id, reference) do update set title = excluded.title
            returning id
            """,
            (org_id, spec["reference"], spec["title"], department["id"], user_id,
             spec["remote"], low, high, currency, spec["body"]),
        )
        if not conn.execute("select 1 from job_stage where job_id = %s", (job["id"],)).fetchone():
            conn.execute(
                """
                insert into job_stage (org_id, job_id, name, kind, position, is_terminal)
                select %s, %s, s.name, s.kind, s.position, s.is_terminal
                  from pipeline_template_stage s
                  join pipeline_template t on t.id = s.template_id
                 where t.org_id = %s and t.is_default
                """,
                (org_id, job["id"], org_id),
            )
        name = spec["city"] or spec["country"]
        place = one(
            conn,
            "insert into location (org_id, name, city, country_code) values (%s,%s,%s,%s)"
            " on conflict (org_id, name) do update set country_code = excluded.country_code"
            " returning id",
            (org_id, name, spec["city"], spec["country"]),
        )
        conn.execute(
            "insert into job_location (org_id, job_id, location_id) values (%s,%s,%s)"
            " on conflict do nothing",
            (org_id, job["id"], place["id"]),
        )
        if channel:
            conn.execute(
                """
                insert into job_posting (org_id, job_id, channel_id, locale, title, body_md,
                                         status, published_at)
                values (%s,%s,%s,'en',%s,%s,'published', now() - interval '18 days')
                on conflict (job_id, channel_id, locale) do nothing
                """,
                (org_id, job["id"], channel["id"], spec["title"], spec["body"]),
            )
        # The demo team works these jobs, so each role sees candidates and
        # interviews on its own Overview.
        conn.execute(
            """
            insert into job_team_member (org_id, job_id, user_id, role)
            select %s, %s, u.id, t.role::job_team_role
              from (values ('recruiter@example.test', 'recruiter'),
                           ('hiring.manager@example.test', 'hiring_manager'),
                           ('interviewer@example.test', 'interviewer')) as t(email, role)
              join app_user u on u.email = t.email
            on conflict (job_id, user_id, role) do nothing
            """,
            (org_id, job["id"]),
        )
        jobs[spec["family"]] = {"id": job["id"]}

    backend = conn.execute(
        "select id from job where org_id = %s and reference = %s", (org_id, BACKEND_REFERENCE)
    ).fetchone()
    if backend:
        jobs["engineering"] = {"id": backend["id"]}
    for job in jobs.values():
        job["stages"] = conn.execute(
            "select id, kind from job_stage where job_id = %s order by position", (job["id"],)
        ).fetchall()
    return jobs


def add_person(
    conn: Conn,
    rng: random.Random,
    org_id: Any,
    user_id: Any,
    index: int,
    jobs: dict[str, dict[str, Any]],
    reasons: list[dict[str, Any]],
    sources: list[dict[str, Any]],
) -> bool:
    first, last, email = person_identity(index)
    if conn.execute(
        "select 1 from candidate_email where org_id = %s and email = %s", (org_id, email)
    ).fetchone():
        return False

    family_name = rng.choice(list(FAMILIES))
    family = FAMILIES[family_name]
    city, region, country, phone_prefix = rng.choice(PLACES)
    years = rng.randint(1, 14)
    title = family["titles"][min(len(family["titles"]) - 1, years // 4)]
    company = rng.choice(COMPANIES)
    source = rng.choice(sources) if sources else None

    person = one(
        conn,
        """
        insert into candidate (org_id, first_name, last_name, headline, current_title,
                               current_company, city, region, country_code, source_id, created_by)
        values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id
        """,
        (org_id, first, last, f"{title} with {years} years' experience", title, company,
         city, region, country, source["id"] if source else None, user_id),
    )
    cid = person["id"]
    conn.execute(
        "insert into candidate_email (org_id, candidate_id, email, is_primary)"
        " values (%s,%s,%s,true)",
        (org_id, cid, email),
    )
    if rng.random() < 0.8:
        conn.execute(
            "insert into candidate_phone (org_id, candidate_id, phone, is_primary)"
            " values (%s,%s,%s,true)",
            (org_id, cid, f"{phone_prefix}{rng.randint(100, 999)}"),
        )
    conn.execute(
        "insert into candidate_link (org_id, candidate_id, kind, url) values (%s,%s,'linkedin',%s)",
        (org_id, cid, f"https://linkedin.{DOMAIN}/in/{slug(first)}-{slug(last)}-{index}"),
    )
    if family_name in ("engineering", "data") and rng.random() < 0.6:
        conn.execute(
            "insert into candidate_link (org_id, candidate_id, kind, url)"
            " values (%s,%s,'github',%s)",
            (org_id, cid, f"https://github.{DOMAIN}/{slug(first)}{index}"),
        )
    if family_name == "design":
        conn.execute(
            "insert into candidate_link (org_id, candidate_id, kind, url)"
            " values (%s,%s,'portfolio',%s)",
            (org_id, cid, f"https://portfolio.{DOMAIN}/{slug(first)}-{slug(last)}"),
        )

    # About a quarter still carry unchecked resume details, so "Needs profile
    # review" has people in it.
    parsed = rng.random() < 0.25
    source_kind = "parsed" if parsed else "recruiter"
    confirmed = None if parsed else dt.datetime.now(dt.UTC)

    # Work history, newest first: the current job, then one or two before it.
    start = TODAY.replace(day=1) - dt.timedelta(days=365 * rng.randint(1, 3))
    roles: list[tuple[str, str, dt.date, dt.date | None, bool]] = [
        (company, title, start, None, True)
    ]
    end = start
    for earlier in range(rng.randint(1, 2)):
        length = dt.timedelta(days=365 * rng.randint(1, 4))
        roles.append(
            (rng.choice([c for c in COMPANIES if c != company]),
             family["titles"][max(0, family["titles"].index(title) - earlier - 1)],
             end - length, end, False)
        )
        end = end - length
    for position, (employer, role, began, ended, current) in enumerate(roles):
        conn.execute(
            """
            insert into candidate_work_experience (org_id, candidate_id, company, title, location,
                start_date, end_date, is_current, description, position, source, confirmed_at)
            values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """,
            (org_id, cid, employer, role, city, began, ended, current,
             f"{role} work across {', '.join(rng.sample(family['skills'], 3))}.",
             position, source_kind, confirmed),
        )

    degree, field = rng.choice(family["degrees"])
    graduated = end.year - rng.randint(0, 2)
    conn.execute(
        """
        insert into candidate_education (org_id, candidate_id, institution, degree,
            field_of_study, start_date, end_date, position, source, confirmed_at)
        values (%s,%s,%s,%s,%s,%s,%s,0,%s,%s)
        """,
        (org_id, cid, rng.choice(UNIVERSITIES), degree, field,
         dt.date(graduated - 3, 9, 1), dt.date(graduated, 6, 30), source_kind, confirmed),
    )

    for skill_name in rng.sample(family["skills"], rng.randint(3, 6)):
        skill = one(
            conn,
            "insert into skill (org_id, name) values (%s,%s)"
            " on conflict (org_id, name) do update set name = excluded.name returning id",
            (org_id, skill_name),
        )
        conn.execute(
            "insert into candidate_skill (org_id, candidate_id, skill_id, years, source,"
            " confirmed_at) values (%s,%s,%s,%s,%s,%s) on conflict do nothing",
            (org_id, cid, skill["id"], rng.randint(1, years), source_kind, confirmed),
        )

    # Most people applied to the job that matches what they do; some are only
    # in the talent pool, so not every profile has an application.
    job = jobs.get(family_name)
    if job is None or rng.random() < 0.15:
        return True
    days_ago = rng.randint(2, 40)
    applied = dt.datetime.now(dt.UTC) - dt.timedelta(days=days_ago)
    application = one(
        conn,
        "insert into application (org_id, candidate_id, job_id, source_id, applied_at)"
        " values (%s,%s,%s,%s,%s) returning id",
        (org_id, cid, job["id"], source["id"] if source else None, applied),
    )
    stages = [s for s in job["stages"] if s["kind"] != "hired"]
    conn.execute(
        "insert into decision (org_id, application_id, decision_type, to_stage_id, actor_kind,"
        " actor_user_id, occurred_at) values (%s,%s,'apply',%s,'user',%s,%s)",
        (org_id, application["id"], stages[0]["id"], user_id, applied),
    )
    # Walk them some way down the pipeline, a few days per step.
    moved = applied
    for step in range(rng.choice([0, 0, 1, 1, 2, 2, 3, 4])):
        if step + 1 >= len(stages):
            break
        moved = min(moved + dt.timedelta(days=rng.randint(1, 5)), dt.datetime.now(dt.UTC))
        conn.execute(
            "insert into decision (org_id, application_id, decision_type, to_stage_id,"
            " actor_kind, actor_user_id, occurred_at) values (%s,%s,'advance',%s,'user',%s,%s)",
            (org_id, application["id"], stages[step + 1]["id"], user_id, moved),
        )
    # About one in six is turned down, always with a reason, as the product requires.
    usable = [r for r in reasons if not r["requires_note"]]
    if usable and rng.random() < 0.17:
        conn.execute(
            "insert into decision (org_id, application_id, decision_type, reason_code_id,"
            " actor_kind, actor_user_id, occurred_at) values (%s,%s,'reject',%s,'user',%s,%s)",
            (org_id, application["id"], rng.choice(usable)["id"], user_id,
             min(moved + dt.timedelta(days=2), dt.datetime.now(dt.UTC))),
        )
    if rng.random() < 0.3:
        conn.execute(
            # A note belongs to one thing: here, the person.
            "insert into note (org_id, candidate_id, body_md, visibility, author_id)"
            " values (%s,%s,%s,'team',%s)",
            (org_id, cid, rng.choice(NOTES), user_id),
        )
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--count", type=int, default=40, help="how many people (default 40)")
    args = parser.parse_args()
    if not 1 <= args.count <= 500:
        print("--count must be between 1 and 500.", file=sys.stderr)
        return 1
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set.", file=sys.stderr)
        return 1

    with psycopg.connect(url, row_factory=dict_row) as conn:
        org = conn.execute("select id from organization where slug = 'dev'").fetchone()
        user = conn.execute(
            "select id from app_user where email = 'dev@example.test'"
        ).fetchone()
        if not org or not user:
            print("Run db/seed_dev.py first.", file=sys.stderr)
            return 1
        jobs = ensure_jobs(conn, org["id"], user["id"])
        reasons = conn.execute(
            "select id, requires_note from reason_code"
            " where org_id = %s and category = 'rejection' and is_active",
            (org["id"],),
        ).fetchall()
        sources = conn.execute(
            "select id from candidate_source where org_id = %s and is_active", (org["id"],)
        ).fetchall()
        # A generator per person, so each one comes out the same on every run,
        # whether or not the people before them were already there.
        added = sum(
            add_person(
                conn, random.Random(2026_000 + index), org["id"], user["id"], index, jobs,
                reasons, sources,
            )
            for index in range(args.count)
        )
        referred = ensure_referrals(conn, org["id"], args.count)
        hires = ensure_hires(conn, org["id"], user["id"], args.count)
        interviews = ensure_interviews(conn, org["id"], user["id"], args.count)
        ensure_panels(conn, org["id"])
        agreed, pooled = ensure_talent_pools(conn, org["id"], user["id"], args.count)
        conn.commit()

    print(f"jobs        {len(JOBS)} demo jobs present and published")
    print(f"candidates  {added} added, {args.count - added} already there")
    print(f"referrals   {referred} added")
    print(f"hires       {hires} added")
    print(f"interviews  {interviews} booked")
    print(f"pools       {agreed} agreed to be kept on file, {pooled} added to pools")
    print(f"all use     *@{DOMAIN}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
