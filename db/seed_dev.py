"""Seed a development organization with a job, stages and a few candidates.

    DATABASE_URL=postgres://... python db/seed_dev.py

Runs as the migrating user, not as ats_app, so it bypasses row-level security
and can create the first organization. Never run this against production; it
exists so a contributor has something on the board within a minute of cloning.
"""

from __future__ import annotations

import os
import sys

import psycopg
from psycopg.rows import dict_row

DEV_PASSWORD = "development-password"

DEMO_USERS = [
    ("dev@example.test", "Dev Recruiter", "admin"),
    ("superadmin@example.test", "Sam Super Admin", "owner"),
    ("recruiter@example.test", "Riley Recruiter", "recruiter"),
    ("hiring.manager@example.test", "Harper Hiring Manager", "hiring_manager"),
    ("interviewer@example.test", "Ivy Interviewer", "interviewer"),
]

CANDIDATES = [
    ("Ada", "Lovelace", "ada@example.test"),
    ("Grace", "Hopper", "grace@example.test"),
    ("Alan", "Turing", "alan@example.test"),
    ("Katherine", "Johnson", "katherine@example.test"),
]


def seed_ai_review(conn: psycopg.Connection, org_id: object, approver: object) -> None:
    """One high-risk model output waiting for a person, so the review screen has work.

    No matching model ships with the project. This is a fixed, labelled example
    of what one would record, with an explanation for every point of the score.
    """
    model = conn.execute(
        """
        insert into ai_model (org_id, key, name, provider, version, purpose,
                              risk_tier, is_active, approved_by, approved_at)
        values (%s,'demo-match-scorer','Demo match scorer (seed data)','internal',
                '0.1.0','match_score','high', true, %s, now())
        on conflict (org_id, key, version) do update set name = excluded.name
        returning id
        """,
        (org_id, approver),
    ).fetchone()
    if conn.execute("select 1 from model_run where ai_model_id = %s", (model["id"],)).fetchone():
        return
    application = conn.execute(
        """
        select a.id from application a
          join candidate_email e on e.candidate_id = a.candidate_id
         where a.org_id = %s and e.email = 'grace@example.test' and a.status = 'active'
         limit 1
        """,
        (org_id,),
    ).fetchone()
    if application is None:
        return
    run = conn.execute(
        """
        insert into model_run (org_id, ai_model_id, application_id, status, score,
                               output, finished_at)
        values (%s,%s,%s,'succeeded',0.420,
                '{"recommendation": "reject", "summary": "Below the bar on required skills"}',
                now())
        returning id
        """,
        (org_id, model["id"], application["id"]),
    ).fetchone()
    conn.execute(
        """
        insert into score_component (org_id, model_run_id, factor_key, factor_label,
                                     weight, value, contribution, evidence, position)
        values (%(o)s,%(r)s,'required_skills','Required skills',0.5,0.40,0.200,
                'Python and PostgreSQL present; Kafka not found',1),
               (%(o)s,%(r)s,'experience','Years of relevant experience',0.3,0.50,0.150,
                '3 years listed against 5 requested',2),
               (%(o)s,%(r)s,'domain','Data-heavy systems',0.2,0.35,0.070,
                'One data pipeline project described',3)
        """,
        {"o": org_id, "r": run["id"]},
    )


def seed_question_bank(
    conn: psycopg.Connection, org_id: object, job_id: object, author: object
) -> None:
    """A small bank, one kit, and that kit attached to the technical stage.

    An empty bank looks broken rather than new, and the questions are the part
    of the feature worth reading: each carries the guidance that keeps a panel
    asking the same thing of every candidate. Where a question maps onto one of
    the default scorecard criteria, it is linked to it.
    """
    # The drafter, registered and approved the way an operator would have to do
    # it deliberately. QUESTION_DRAFTING is still off by default, so nothing
    # calls out to a model until someone switches that on as well. Registered
    # before the guard below, so re-seeding an existing database still gets it.
    conn.execute(
        """
        insert into ai_model (org_id, key, name, provider, version, purpose,
                              risk_tier, is_active, approved_by, approved_at)
        values (%s,'claude-question-drafter','Interview question drafter','anthropic','1.0.0',
                'question_generation','limited', true, %s, now())
        on conflict (org_id, key, version) do nothing
        """,
        (org_id, author),
    )
    # The summariser reads submitted feedback, which makes it high risk: it
    # informs a hiring decision even though it never makes one.
    conn.execute(
        """
        insert into ai_model (org_id, key, name, provider, version, purpose,
                              risk_tier, is_active, approved_by, approved_at)
        values (%s,'claude-feedback-summariser','Panel feedback summariser','anthropic',
                '1.0.0','summarization','high', true, %s, now())
        on conflict (org_id, key, version) do nothing
        """,
        (org_id, author),
    )

    if conn.execute(
        "select 1 from interview_question where org_id = %s limit 1", (org_id,)
    ).fetchone():
        return

    criteria = {
        row["name"].casefold(): row["id"]
        for row in conn.execute(
            "select a.id, a.name from scorecard_attribute a"
            " join scorecard_template t on t.id = a.template_id where t.org_id = %s",
            (org_id,),
        ).fetchall()
    }

    def criterion(*names: str) -> object:
        for name in names:
            found = criteria.get(name.casefold())
            if found is not None:
                return found
        return None

    questions = [
        (
            "Walk me through a system you designed. What did you get wrong?",
            "Listen for a specific system, not a category. The second half matters"
            " more than the first: an engineer who cannot name a mistake either has"
            " not built much or is not reflecting on it. Strong answers name a"
            " tradeoff they would now make differently and say why.",
            ["system design", "reflection"],
            criterion("Technical depth", "Problem solving"),
        ),
        (
            "Tell me about a production incident you were part of.",
            "Listen for what they changed afterwards, not for heroics during. The"
            " signal is whether the fix was a patch or a change to how the team"
            " works. Blameless description of others is a good sign.",
            ["ownership", "incident response"],
            criterion("Ownership", "Technical depth"),
        ),
        (
            "Describe a time you disagreed with a technical decision on your team.",
            "Listen for how they made the case and what happened when they lost."
            " Strong answers include committing to a decision they argued against."
            " A candidate with no example here is worth a follow-up, not a mark down.",
            ["collaboration", "communication"],
            criterion("Collaboration", "Communication"),
        ),
        (
            "What part of your last codebase would you change if you had a free week?",
            "An opening question; it rarely scores on its own. It shows whether they"
            " hold an opinion about the code they work in every day, and how they"
            " talk about work they inherited.",
            ["context"],
            None,
        ),
        (
            "How do you decide something is ready to ship?",
            "Listen for a real threshold rather than 'when tests pass'. Strong"
            " answers mention who else is involved and what they do when the"
            " threshold and the deadline disagree.",
            ["judgement", "quality"],
            criterion("Ownership", "Problem solving"),
        ),
    ]

    created = []
    for prompt, guidance, tags, attribute in questions:
        row = conn.execute(
            "insert into interview_question (org_id, prompt, guidance, tags, attribute_id,"
            " created_by) values (%s,%s,%s,%s,%s,%s) returning id",
            (org_id, prompt, guidance, tags, attribute, author),
        ).fetchone()
        created.append(row["id"])

    kit = conn.execute(
        "insert into interview_question_set (org_id, name, description, created_by)"
        " values (%s,'Backend technical screen','The default list for a first"
        " technical conversation. Edit it rather than improvising per panel.',%s)"
        " returning id",
        (org_id, author),
    ).fetchone()
    for position, question_id in enumerate(created[:4]):
        conn.execute(
            "insert into interview_question_set_item (org_id, set_id, question_id, position)"
            " values (%s,%s,%s,%s)",
            (org_id, kit["id"], question_id, position),
        )

    # The default pipeline is Applied / Review / Screen / Interview / Offer /
    # Hired, so the kit belongs on Interview. Named stages rather than an
    # offset: a pipeline edited later should not silently move the kit.
    stage = None
    for name in ("Interview", "Screen", "Technical"):
        stage = conn.execute(
            "select id from job_stage where job_id = %s and name ilike %s"
            " order by position limit 1",
            (job_id, name),
        ).fetchone()
        if stage:
            break
    if stage:
        conn.execute(
            "insert into job_stage_question_set (org_id, job_stage_id, set_id)"
            " values (%s,%s,%s) on conflict do nothing",
            (org_id, stage["id"], kit["id"]),
        )


def seed_hiring_team(
    conn: psycopg.Connection, org_id: object, job_id: object, organizer: object
) -> None:
    """Put each non-admin persona on the job, so every role has its real view of it.

    Without an assignment a recruiter, hiring manager or interviewer sees no
    jobs at all, which is correct and useless for trying the product as them.
    Ada gets an upcoming interview with the seeded interviewer on the panel.
    """
    people = {
        row["email"]: row["id"]
        for row in conn.execute(
            "select u.id, u.email from app_user u join membership m on m.user_id = u.id"
            " where m.org_id = %s",
            (org_id,),
        ).fetchall()
    }
    conn.execute(
        "update job set hiring_manager_id = %s where id = %s",
        (people["hiring.manager@example.test"], job_id),
    )
    for email, role in (
        ("recruiter@example.test", "recruiter"),
        ("interviewer@example.test", "interviewer"),
    ):
        conn.execute(
            "insert into job_team_member (org_id, job_id, user_id, role) values (%s,%s,%s,%s)"
            " on conflict (job_id, user_id, role) do nothing",
            (org_id, job_id, people[email], role),
        )

    application = conn.execute(
        """
        select a.id from application a
          join candidate_email e on e.candidate_id = a.candidate_id
         where a.job_id = %s and e.email = 'ada@example.test'
         limit 1
        """,
        (job_id,),
    ).fetchone()
    if application is None or conn.execute(
        "select 1 from interview where application_id = %s"
        " and title = 'Seeded technical interview'",
        (application["id"],),
    ).fetchone():
        return
    interview = conn.execute(
        """
        insert into interview (org_id, application_id, kind, title, status, scheduled_start,
                               scheduled_end, timezone, created_by)
        values (%s,%s,'technical','Seeded technical interview','scheduled',
                date_trunc('hour', now()) - interval '1 day',
                date_trunc('hour', now()) - interval '23 hours', 'UTC', %s)
        returning id
        """,
        (org_id, application["id"], organizer),
    ).fetchone()
    conn.execute(
        "insert into interview_participant (org_id, interview_id, user_id, role)"
        " values (%s,%s,%s,'interviewer')",
        (org_id, interview["id"], people["interviewer@example.test"]),
    )


def main() -> int:
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set.", file=sys.stderr)
        return 1

    with psycopg.connect(url, row_factory=dict_row) as conn:
        existing = conn.execute(
            "select id from organization where slug = 'dev'"
        ).fetchone()
        if existing:
            print("Development organization already seeded.")
            org_id = existing["id"]
        else:
            org_id = conn.execute(
                "insert into organization (name, slug) values ('Dev Co','dev') returning id"
            ).fetchone()["id"]
            conn.execute("select install_org_defaults(%s)", (org_id,))

        # Known development passwords are obvious on purpose: this script is
        # for local work only and says so at the top. Seed every supported
        # workspace role so persona workflows can be tested without changing
        # membership rows by hand.
        from ats.core.auth import hash_password

        seeded_users = []
        primary_user = None
        for email, full_name, role in DEMO_USERS:
            user = conn.execute(
                """
                insert into app_user (email, full_name) values (%s,%s)
                on conflict (email) do update set full_name = excluded.full_name
                returning id
                """,
                (email, full_name),
            ).fetchone()
            conn.execute(
                """
                insert into membership (org_id, user_id, role, can_view_eeo)
                values (%s,%s,%s,%s)
                on conflict (org_id, user_id) do update
                set role = excluded.role, can_view_eeo = excluded.can_view_eeo
                """,
                (org_id, user["id"], role, role in {"owner", "admin"}),
            )
            conn.execute(
                """
                insert into user_credential (user_id, kind, secret)
                values (%s,'password',%s)
                on conflict (user_id) where kind = 'password'
                do update set secret = excluded.secret, failed_attempts = 0, locked_until = null
                """,
                (user["id"], hash_password(DEV_PASSWORD)),
            )
            seeded_users.append((email, role))
            if email == "dev@example.test":
                primary_user = user
        user = primary_user
        assert user is not None

        # Register and approve the model parser so RESUME_PARSER=claude works in
        # development. Production is expected to do this deliberately: the
        # approval is a named person signing off on a system that will read
        # candidate documents, which is the point of the AI register.
        conn.execute(
            """
            insert into ai_model (org_id, key, name, provider, version, purpose,
                                  risk_tier, is_active, approved_by, approved_at)
            values (%s,'claude-opus-5','Resume parser','anthropic','1.0.0',
                    'resume_parse','limited', true, %s, now())
            on conflict (org_id, key, version) do nothing
            """,
            (org_id, user["id"]),
        )

        job = conn.execute(
            """
            insert into job (org_id, reference, title, status, created_by, opened_at,
                             employment_type, is_remote)
            values (%s,'ENG-001','Backend Engineer','open',%s, now(),'full_time',true)
            on conflict (org_id, reference) do update set title = excluded.title
            returning id
            """,
            (org_id, user["id"]),
        ).fetchone()

        if not conn.execute(
            "select 1 from job_stage where job_id = %s", (job["id"],)
        ).fetchone():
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

        # A remote job's places are where its hires may live. Without a country
        # Google for Jobs refuses the posting, so the careers page carries no
        # JobPosting markup, and the demo should show what a real job gets.
        place = conn.execute(
            """
            insert into location (org_id, name, country_code) values (%s,'GB','GB')
            on conflict (org_id, name) do update set country_code = excluded.country_code
            returning id
            """,
            (org_id,),
        ).fetchone()
        conn.execute(
            "insert into job_location (org_id, job_id, location_id) values (%s,%s,%s)"
            " on conflict do nothing",
            (org_id, job["id"], place["id"]),
        )

        stages = conn.execute(
            "select id, name from job_stage where job_id = %s order by position",
            (job["id"],),
        ).fetchall()

        # Publish it, so the public careers site has something to show. Without
        # a published posting there is no careers site at all.
        channel = conn.execute(
            "select id from posting_channel where org_id = %s and kind = 'careers_site'"
            " limit 1",
            (org_id,),
        ).fetchone()
        if channel:
            conn.execute(
                """
                insert into job_posting (org_id, job_id, channel_id, locale, title,
                                         body_md, status, published_at)
                values (%s,%s,%s,'en',%s,%s,'published', now())
                on conflict (job_id, channel_id, locale)
                do update set status = 'published', published_at = now()
                """,
                (
                    org_id,
                    job["id"],
                    channel["id"],
                    "Backend Engineer",
                    "We are looking for a backend engineer to work on data-heavy "
                    "systems.\n\nYou will own services end to end, from schema "
                    "to deployment.",
                ),
            )

        # A privacy notice, so consent recorded at application time points at the
        # exact wording the applicant was shown.
        conn.execute(
            """
            insert into privacy_notice (org_id, locale, version, kind, body_md, effective_from)
            values (%s,'en','2026-09-01','privacy',
                    'We process your application to consider you for this role.',
                    now())
            on conflict (org_id, kind, locale, version) do nothing
            """,
            (org_id,),
        )

        source = conn.execute(
            "select id from candidate_source where org_id = %s and name = 'Careers site'",
            (org_id,),
        ).fetchone()

        created = 0
        for index, (first, last, email) in enumerate(CANDIDATES):
            if conn.execute(
                "select 1 from candidate_email where org_id = %s and email = %s",
                (org_id, email),
            ).fetchone():
                continue

            cand = conn.execute(
                "insert into candidate (org_id, first_name, last_name, source_id)"
                " values (%s,%s,%s,%s) returning id",
                (org_id, first, last, source["id"] if source else None),
            ).fetchone()
            conn.execute(
                "insert into candidate_email (org_id, candidate_id, email, is_primary)"
                " values (%s,%s,%s,true)",
                (org_id, cand["id"], email),
            )
            app = conn.execute(
                "insert into application (org_id, candidate_id, job_id, source_id)"
                " values (%s,%s,%s,%s) returning id",
                (org_id, cand["id"], job["id"], source["id"] if source else None),
            ).fetchone()

            # Walk each candidate a different distance down the pipeline, so the
            # board has something to show and the stage-duration view has rows.
            conn.execute(
                "insert into decision (org_id, application_id, decision_type, to_stage_id,"
                " actor_kind, actor_user_id) values (%s,%s,'apply',%s,'user',%s)",
                (org_id, app["id"], stages[0]["id"], user["id"]),
            )
            for step in range(min(index, len(stages) - 2)):
                conn.execute(
                    "insert into decision (org_id, application_id, decision_type,"
                    " from_stage_id, to_stage_id, actor_kind, actor_user_id)"
                    " values (%s,%s,'advance',%s,%s,'user',%s)",
                    (
                        org_id,
                        app["id"],
                        stages[step]["id"],
                        stages[step + 1]["id"],
                        user["id"],
                    ),
                )
            created += 1

        seed_ai_review(conn, org_id, user["id"])
        seed_hiring_team(conn, org_id, job["id"], user["id"])
        seed_question_bank(conn, org_id, job["id"], user["id"])
        conn.commit()

    print(f"organization  {org_id}")
    print(f"user          {user['id']}")
    print(f"job           {job['id']}")
    print(f"candidates    {created} created")
    print()
    print(f"sign in as   dev@example.test / {DEV_PASSWORD}")
    print("demo roles  " + ", ".join(f"{email} ({role})" for email, role in seeded_users))
    print()
    print("Sign in, keeping the session cookie:")
    print("  curl -c jar.txt -X POST http://localhost:8000/api/auth/login \\")
    print("    -H 'Content-Type: application/json' \\")
    print(f"    -d '{{\"email\": \"dev@example.test\", \"password\": \"{DEV_PASSWORD}\"}}'")
    print()
    print("Then use it:")
    print(f"  curl -b jar.txt http://localhost:8000/api/jobs/{job['id']}/board")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
