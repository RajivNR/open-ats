"""Persisting a parse, with provenance.

The rule this module exists to enforce: a parse never overwrites something a
person confirmed. Re-running a better parser a year later must not quietly
replace the employer a candidate corrected by hand, and it must not silently
drop a row a recruiter added.

So a reparse clears only rows that are still `source = 'parsed'` and still
unconfirmed. Everything else is left exactly where it is.
"""

from __future__ import annotations

import datetime as dt
import re
import unicodedata
import uuid
from typing import Any

from psycopg.rows import DictRow
from psycopg.types.json import Jsonb

from ats.core.parsing.matching import reviewed_matches
from ats.core.parsing.types import ParsedResume, ParseOutcome
from ats.db import Conn

_YMD = re.compile(r"^(\d{4})(?:-(\d{1,2}))?(?:-(\d{1,2}))?$")


class ParserNotRegistered(Exception):
    """Raised when a model parser has no approved entry in the AI register."""


_WEB_URL = re.compile(r"^https?://\S+$", re.I)


def to_date(value: str | None) -> dt.date | None:
    """Normalise a partial date, or give up.

    A partial date becomes the first of the period, which is a convention, not a
    fact. Returning None for anything unrecognised is deliberate: a null start
    date is visibly missing, where a fabricated one is not.
    """
    if not value:
        return None
    match = _YMD.match(value.strip())
    if not match:
        return None
    year, month, day = match.group(1), match.group(2), match.group(3)
    try:
        return dt.date(int(year), int(month or 1), int(day or 1))
    except ValueError:
        return None


def confidence(resume: ParsedResume) -> float:
    """Coverage of the fields that matter, not the model's opinion of itself.

    Asking a model to score its own confidence produces a number that correlates
    with fluency rather than accuracy. Counting what was actually found is less
    sophisticated and more honest.
    """
    checks = [
        bool(resume.first_name or resume.last_name),
        bool(resume.emails),
        bool(resume.phones),
        bool(resume.work_experience),
        bool(resume.education),
        bool(resume.skills),
        bool(resume.current_title or resume.headline),
    ]
    return round(sum(checks) / len(checks), 3)


async def ensure_registered(conn: Conn, org_id: uuid.UUID, parser: Any) -> None:
    """Check the AI register before the model is called, not after.

    Doing this at persist time would mean paying for an inference we then refuse
    to store. Callers run this first so an unapproved model costs nothing.
    """
    if parser.model_key is None:
        return
    found = await (
        await conn.execute(
            "select 1 from ai_model where org_id = %s and key = %s and version = %s"
            " and is_active limit 1",
            (org_id, parser.model_key, parser.model_version),
        )
    ).fetchone()
    if found is None:
        raise ParserNotRegistered(
            f"No active, approved ai_model for key={parser.model_key!r} "
            f"version={parser.model_version!r}. Register and approve it before "
            "parsing with a model."
        )


async def _register_model_run(
    conn: Conn, org_id: uuid.UUID, document_id: uuid.UUID, outcome: ParseOutcome
) -> uuid.UUID:
    """Record the invocation in the AI register, or refuse if the model is not approved.

    Refusing is the point. ai_model is the inventory an operator is expected to
    keep under the AI Act, and a model nobody signed off should not be running
    against candidate documents. Seeding registers the parser; production is
    expected to approve it deliberately.
    """
    model = await (
        await conn.execute(
            """
            select id from ai_model
             where org_id = %s and key = %s and version = %s and is_active
             limit 1
            """,
            (org_id, outcome.model_key, outcome.model_version),
        )
    ).fetchone()

    if model is None:
        raise ParserNotRegistered(
            f"No active, approved ai_model for key={outcome.model_key!r} "
            f"version={outcome.model_version!r}. Register and approve it before "
            "parsing with a model."
        )

    run = await (
        await conn.execute(
            """
            insert into model_run (org_id, ai_model_id, document_id, status,
                                   input_snapshot, output, started_at, finished_at,
                                   latency_ms)
            values (%s,%s,%s,%s,%s,%s, now(), now(), %s)
            returning id
            """,
            (
                org_id,
                model["id"],
                document_id,
                "succeeded" if outcome.status != "failed" else "failed",
                # The document reference, not its contents. The bytes are already
                # stored once; copying them into the log duplicates the personal
                # data an erasure request would then have to find twice.
                Jsonb(
                    {
                        "document_id": str(document_id),
                        "input_tokens": outcome.input_tokens,
                        "output_tokens": outcome.output_tokens,
                    }
                ),
                Jsonb(outcome.raw) if outcome.raw is not None else None,
                outcome.latency_ms,
            ),
        )
    ).fetchone()
    assert run is not None
    return uuid.UUID(str(run["id"]))


async def _clear_superseded(conn: Conn, candidate_id: uuid.UUID) -> None:
    """Remove previous machine guesses that nobody has confirmed."""
    for table in (
        "candidate_work_experience",
        "candidate_education",
        "candidate_skill",
    ):
        await conn.execute(
            f"delete from {table} "  # noqa: S608 - table name is from this literal tuple
            "where candidate_id = %s and source = 'parsed' and confirmed_at is null",
            (candidate_id,),
        )


async def persist(
    conn: Conn,
    *,
    org_id: uuid.UUID,
    candidate_id: uuid.UUID | None,
    document_id: uuid.UUID,
    outcome: ParseOutcome,
    existing_model_run_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Write the parse and its normalised rows. Returns the resume_parse id."""
    # Serialize parses of one profile/document so concurrent uploads cannot leave
    # two current parses or clear each other's freshly extracted rows.
    if candidate_id is not None:
        await conn.execute("select id from candidate where id=%s for update", (candidate_id,))
    await conn.execute("select id from document where id=%s for update", (document_id,))
    model_run_id: uuid.UUID | None = existing_model_run_id
    if outcome.model_key is not None and model_run_id is None:
        model_run_id = await _register_model_run(conn, org_id, document_id, outcome)

    # Only one parse of a document is current; the rest are history.
    await conn.execute(
        "update resume_parse set is_current = false where document_id = %s and is_current",
        (document_id,),
    )

    resume = outcome.resume
    parse = await (
        await conn.execute(
            """
            insert into resume_parse (org_id, document_id, parser_name, parser_version,
                                      status, raw, confidence, is_current, error,
                                      finished_at, model_run_id, normalized_profile)
            values (%s,%s,%s,%s,%s,%s,%s,true,%s, now(), %s, %s)
            returning id
            """,
            (
                org_id,
                document_id,
                outcome.parser_name,
                outcome.parser_version,
                outcome.status,
                Jsonb(outcome.raw) if outcome.raw is not None else None,
                confidence(resume) if resume else None,
                outcome.error,
                model_run_id,
                Jsonb(resume.model_dump(mode="json")) if resume else None,
            ),
        )
    ).fetchone()
    assert parse is not None
    parse_id = uuid.UUID(str(parse["id"]))

    if resume is None or candidate_id is None:
        return parse_id

    await _clear_superseded(conn, candidate_id)

    # Identity fields fill blanks only. A recruiter who fixed a misread name
    # should not have to fix it again after a reparse.
    await conn.execute(
        """
        update candidate
           set first_name      = coalesce(first_name, %s),
               last_name       = coalesce(last_name, %s),
               preferred_name  = coalesce(preferred_name, %s),
               headline        = coalesce(headline, %s),
               current_title   = coalesce(current_title, %s),
               current_company = coalesce(current_company, %s),
               city            = coalesce(city, %s),
               region          = coalesce(region, %s),
               country_code    = coalesce(country_code, %s)
         where id = %s
        """,
        (
            resume.first_name,
            resume.last_name,
            resume.preferred_name,
            resume.headline,
            resume.current_title,
            resume.current_company,
            resume.city,
            resume.region,
            (resume.country_code or "").upper()[:2] or None,
            candidate_id,
        ),
    )

    for email in resume.emails:
        await conn.execute(
            """
            insert into candidate_email (org_id, candidate_id, email, is_primary)
            values (%s,%s,%s,not exists (
                select 1 from candidate_email where candidate_id=%s and is_primary
            )) on conflict (candidate_id, email) do nothing
            """,
            (org_id, candidate_id, email, candidate_id),
        )

    for phone in resume.phones:
        await conn.execute(
            """
            insert into candidate_phone (org_id, candidate_id, phone)
            values (%s,%s,%s) on conflict (candidate_id, phone) do nothing
            """,
            (org_id, candidate_id, phone),
        )

    for link in resume.links:
        # A model reading a CV can be talked into any "link"; only web
        # addresses are kept, so nothing like javascript: reaches an href.
        if not _WEB_URL.match(link.url.strip()) or len(link.url) > 2000:
            continue
        kind = link.kind if link.kind in {"linkedin", "github", "portfolio", "website"} else "other"
        await conn.execute(
            """
            insert into candidate_link (org_id, candidate_id, kind, url)
            values (%s,%s,%s,%s) on conflict (candidate_id, url) do nothing
            """,
            (org_id, candidate_id, kind, link.url.strip()),
        )

    work_rows = await _reviewed_rows(
        conn, candidate_id, "candidate_work_experience", "work_experience"
    )
    matched_work = reviewed_matches(
        [r.model_dump() for r in resume.work_experience], work_rows, work=True
    )
    next_work_position = max((r["position"] for r in work_rows), default=-1) + 1
    for position, role in enumerate(resume.work_experience):
        if position in matched_work:
            continue
        await conn.execute(
            """
            insert into candidate_work_experience
                (org_id, candidate_id, company, title, location, start_date, end_date,
                 is_current, description, position, source, source_parse_id, source_position)
            values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'parsed',%s,%s)
            """,
            (
                org_id,
                candidate_id,
                role.company,
                role.title,
                role.location,
                to_date(role.start_date),
                None if role.is_current else to_date(role.end_date),
                role.is_current,
                role.description,
                next_work_position + position,
                parse_id,
                position,
            ),
        )

    education_rows = await _reviewed_rows(conn, candidate_id, "candidate_education", "education")
    matched_education = reviewed_matches(
        [r.model_dump() for r in resume.education], education_rows, work=False
    )
    next_education_position = max((r["position"] for r in education_rows), default=-1) + 1
    for position, study in enumerate(resume.education):
        if position in matched_education:
            continue
        await conn.execute(
            """
            insert into candidate_education
                (org_id, candidate_id, institution, degree, field_of_study,
                 start_date, end_date, grade, position, source, source_parse_id, source_position)
            values (%s,%s,%s,%s,%s,%s,%s,%s,%s,'parsed',%s,%s)
            """,
            (
                org_id,
                candidate_id,
                study.institution,
                study.degree,
                study.field_of_study,
                to_date(study.start_date),
                to_date(study.end_date),
                study.grade,
                next_education_position + position,
                parse_id,
                position,
            ),
        )

    reviewed_skills = await (
        await conn.execute(
            "select s.name,cs.source_skill_name from candidate_skill cs"
            " join skill s on s.id=cs.skill_id"
            " where cs.candidate_id=any(candidate_family(%s))"
            " and (cs.source <> 'parsed' or cs.confirmed_at is not null)",
            (candidate_id,),
        )
    ).fetchall()
    skill_aliases = {
        " ".join(unicodedata.normalize("NFKC", str(value)).casefold().split())
        for row in reviewed_skills
        for value in (row["name"], row["source_skill_name"])
        if value
    }
    for raw_skill in resume.skills:
        skill_name = raw_skill.strip()
        if not skill_name:
            continue
        if " ".join(unicodedata.normalize("NFKC", skill_name).casefold().split()) in skill_aliases:
            continue
        skill = await (
            await conn.execute(
                """
                insert into skill (org_id, name) values (%s,%s)
                on conflict (org_id, name) do update set name = excluded.name
                returning id
                """,
                (org_id, skill_name),
            )
        ).fetchone()
        assert skill is not None
        await conn.execute(
            """
            insert into candidate_skill
                (org_id, candidate_id, skill_id, source, source_parse_id, source_skill_name)
            values (%s,%s,%s,'parsed',%s,%s)
            on conflict (candidate_id, skill_id) do nothing
            """,
            (org_id, candidate_id, skill["id"], parse_id, skill_name),
        )

    return parse_id


async def _reviewed_rows(
    conn: Conn, candidate_id: uuid.UUID, table: str, key: str
) -> list[DictRow]:
    return list(
        await (
            await conn.execute(
                "select r.*, p.normalized_profile->%s->r.source_position as original"
                f" from {table} r"
                " left join resume_parse p on p.id=r.source_parse_id"
                " where r.candidate_id=any(candidate_family(%s))"
                " and (r.source <> 'parsed' or r.confirmed_at is not null)",
                (key, candidate_id),
            )
        ).fetchall()
    )


async def profile(conn: Conn, candidate_id: uuid.UUID) -> dict[str, Any]:
    """The pre-filled profile, with where every value came from.

    The `source` on each row is the whole point. An interface that shows a
    parsed value identically to a confirmed one is how candidates end up
    confirming a machine's mistake without noticing.
    """

    async def rows(sql: str) -> list[DictRow]:
        sql = sql.replace("candidate_id = %s", "candidate_id = any(candidate_family(%s))")
        return list(await (await conn.execute(sql, (candidate_id,))).fetchall())

    person = await (
        await conn.execute(
            """
            select id, first_name, last_name, preferred_name, headline,
                   current_title, current_company, city, region, country_code, redacted_at
              from candidate where id = canonical_candidate(%s)
            """,
            (candidate_id,),
        )
    ).fetchone()

    return {
        "candidate": person,
        "emails": await rows(
            "select id, email, is_primary, verified_at from candidate_email"
            " where candidate_id = %s order by is_primary desc, email"
        ),
        "phones": await rows(
            "select id, phone, is_primary from candidate_phone"
            " where candidate_id = %s order by phone"
        ),
        "links": await rows(
            "select id, kind, url from candidate_link where candidate_id = %s order by kind"
        ),
        "work_experience": await rows(
            "select id, company, title, location, start_date, end_date, is_current,"
            " description, source, confirmed_at from candidate_work_experience"
            " where candidate_id = %s order by position"
        ),
        "education": await rows(
            "select id, institution, degree, field_of_study, start_date, end_date, grade,"
            " source, confirmed_at from candidate_education"
            " where candidate_id = %s order by position"
        ),
        "skills": await rows(
            "select cs.id, s.name, cs.source, cs.confirmed_at from candidate_skill cs"
            " join skill s on s.id = cs.skill_id where cs.candidate_id = %s order by s.name"
        ),
    }
