"""Tests for resume parsing and its provenance guarantees.

No network. The Claude adapter is exercised only through a stub outcome, because
what matters here is what gets stored and what survives a reparse, not whether
the model is good at reading resumes.

    DATABASE_URL=postgres://postgres:...@localhost:5432/postgres pytest db/test
"""

from __future__ import annotations

import asyncio
import datetime as dt
import uuid

import psycopg
import pytest
from conftest import one  # noqa: F401

from ats.core.parsing.heuristic import HeuristicResumeParser
from ats.core.parsing.store import ParserNotRegistered, confidence, persist, profile, to_date
from ats.core.parsing.types import (
    ParsedEducation,
    ParsedLink,
    ParsedResume,
    ParsedWorkExperience,
    ParseOutcome,
)

RESUME_TEXT = """\
Ada Lovelace
ada@example.test | +44 20 7946 0958
https://github.com/ada | https://www.linkedin.com/in/ada

Experience
Analytical Engines Ltd, Principal Engineer, 2019 - present

Education
University of London, BSc Mathematics, 2015 - 2018

Skills
Python, PostgreSQL, Distributed Systems, Rust
"""


def run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------------------
# Date normalisation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2019", dt.date(2019, 1, 1)),
        ("2019-05", dt.date(2019, 5, 1)),
        ("2019-05-17", dt.date(2019, 5, 17)),
        ("2019-5-7", dt.date(2019, 5, 7)),
    ],
)
def test_partial_dates_normalise(raw, expected):
    assert to_date(raw) == expected


@pytest.mark.parametrize("raw", ["Summer 2019", "", None, "not a date", "2019-13"])
def test_unparseable_dates_become_null_rather_than_invented(raw):
    assert to_date(raw) is None


# ---------------------------------------------------------------------------
# Confidence
# ---------------------------------------------------------------------------


def test_confidence_reflects_coverage():
    empty = confidence(ParsedResume())
    full = confidence(
        ParsedResume(
            first_name="Ada",
            emails=["a@b.test"],
            phones=["123456789"],
            work_experience=[ParsedWorkExperience(company="X")],
            education=[ParsedEducation(institution="Y")],
            skills=["Python"],
            headline="Engineer",
        )
    )
    assert empty == 0.0
    assert full == 1.0


# ---------------------------------------------------------------------------
# The local parser
# ---------------------------------------------------------------------------


def test_heuristic_parser_finds_contact_details():
    outcome = run(HeuristicResumeParser().parse(RESUME_TEXT.encode(), "text/plain", "cv.txt"))
    assert outcome.resume is not None
    assert "ada@example.test" in outcome.resume.emails
    assert outcome.resume.phones
    kinds = {link.kind for link in outcome.resume.links}
    assert {"github", "linkedin"} <= kinds
    assert "Python" in outcome.resume.skills


def test_heuristic_parser_reads_profile_links_written_without_a_scheme():
    """Resumes write "linkedin.com/in/ada" far more often than the full URL."""
    bare = (
        "Ada Lovelace\n"
        "ada@example.test\n"
        "linkedin.com/in/ada-lovelace\n"
        "www.github.com/adalovelace\n"
    )
    outcome = run(HeuristicResumeParser().parse(bare.encode(), "text/plain", "cv.txt"))
    assert outcome.resume is not None
    found = {link.kind: link.url for link in outcome.resume.links}
    assert found["linkedin"] == "https://linkedin.com/in/ada-lovelace"
    # Stored with a scheme, because the column holds a URL and a browser will
    # not follow "linkedin.com/in/ada-lovelace".
    assert found["github"] == "https://www.github.com/adalovelace"


def test_heuristic_parser_counts_one_profile_once_however_it_is_written():
    both = (
        "Ada Lovelace\n"
        "ada@example.test\n"
        "https://www.linkedin.com/in/ada-lovelace\n"
        "www.linkedin.com/in/ada-lovelace\n"
    )
    outcome = run(HeuristicResumeParser().parse(both.encode(), "text/plain", "cv.txt"))
    assert outcome.resume is not None
    assert [link.url for link in outcome.resume.links] == [
        "https://www.linkedin.com/in/ada-lovelace"
    ]


def test_heuristic_parser_does_not_invent_links_from_prose_or_addresses():
    """The bare pattern names the two hosts rather than accepting any host.

    A pattern loose enough for "linkedin.com/in/ada" is loose enough for
    "node.js", and an address is not a profile.
    """
    prose = (
        "Ada Lovelace\n"
        "ada@linkedin.com\n"
        "Experienced in node.js, next.js and vue.js development.\n"
        "Shipped github.com/adalovelace/engine.\n"
    )
    outcome = run(HeuristicResumeParser().parse(prose.encode(), "text/plain", "cv.txt"))
    assert outcome.resume is not None
    # The address is not a link, and the trailing full stop is not part of one.
    assert [(link.kind, link.url) for link in outcome.resume.links] == [
        ("github", "https://github.com/adalovelace/engine")
    ]


def test_heuristic_parser_never_claims_success():
    """It does not attempt work history, so it must not report a clean parse."""
    outcome = run(HeuristicResumeParser().parse(RESUME_TEXT.encode(), "text/plain", "cv.txt"))
    assert outcome.status == "partial"


def test_heuristic_parser_reports_an_empty_document_as_failed():
    outcome = run(HeuristicResumeParser().parse(b"   ", "text/plain", "cv.txt"))
    assert outcome.status == "failed"
    assert outcome.resume is None


# ---------------------------------------------------------------------------
# Persistence and provenance
# ---------------------------------------------------------------------------


def _outcome(**overrides) -> ParseOutcome:
    resume = ParsedResume(
        first_name="Ada",
        last_name="Lovelace",
        current_title="Principal Engineer",
        emails=["ada@example.test"],
        phones=["+44 20 7946 0958"],
        links=[ParsedLink(kind="github", url="https://github.com/ada")],
        work_experience=[
            ParsedWorkExperience(
                company="Analytical Engines Ltd",
                title="Principal Engineer",
                start_date="2019",
                is_current=True,
            )
        ],
        education=[ParsedEducation(institution="University of London", degree="BSc")],
        skills=["Python", "PostgreSQL"],
    )
    base = {
        "resume": resume,
        "status": "succeeded",
        "parser_name": "stub",
        "parser_version": "1.0.0",
        "raw": resume.model_dump(mode="json"),
    }
    return ParseOutcome(**{**base, **overrides})


@pytest.fixture
def candidate(conn, org):
    doc = conn.execute(
        """
        insert into document (org_id, candidate_id, kind, filename, storage_key, mime_type,
                              byte_size, checksum_sha256, uploaded_by)
        values (%s,%s,'resume','cv.pdf',%s,'application/pdf',1024,%s,%s)
        returning id
        """,
        (org["org"], org["candidate"], f"k/{uuid.uuid4()}", "a" * 64, org["user"]),
    ).fetchone()
    return {"document": doc["id"], **org}


class _SyncConn:
    """Adapts the sync test connection to the async store functions."""

    def __init__(self, conn):
        self._conn = conn

    async def execute(self, sql, params=None):
        cur = self._conn.execute(sql, params)

        class _Result:
            async def fetchone(inner):
                return cur.fetchone()

            async def fetchall(inner):
                return cur.fetchall()

        return _Result()


def test_persist_writes_rows_tagged_as_parsed(conn, candidate):
    run(
        persist(
            _SyncConn(conn),
            org_id=candidate["org"],
            candidate_id=candidate["candidate"],
            document_id=candidate["document"],
            outcome=_outcome(),
        )
    )
    rows = conn.execute(
        "select source, company, start_date, is_current, confirmed_at"
        " from candidate_work_experience where candidate_id = %s",
        (candidate["candidate"],),
    ).fetchall()
    assert len(rows) == 1
    assert rows[0]["source"] == "parsed"
    assert rows[0]["company"] == "Analytical Engines Ltd"
    assert rows[0]["start_date"] == dt.date(2019, 1, 1)
    # Nothing is confirmed until a person says so.
    assert rows[0]["confirmed_at"] is None


def test_only_one_parse_of_a_document_is_current(conn, candidate):
    for _ in range(2):
        run(
            persist(
                _SyncConn(conn),
                org_id=candidate["org"],
                candidate_id=candidate["candidate"],
                document_id=candidate["document"],
                outcome=_outcome(),
            )
        )
    current = conn.execute(
        "select count(*) n from resume_parse where document_id = %s and is_current",
        (candidate["document"],),
    ).fetchone()
    total = conn.execute(
        "select count(*) n from resume_parse where document_id = %s",
        (candidate["document"],),
    ).fetchone()
    assert current["n"] == 1
    assert total["n"] == 2


def test_a_reparse_does_not_overwrite_a_confirmed_row(conn, candidate):
    """The whole point of the provenance columns."""
    run(
        persist(
            _SyncConn(conn),
            org_id=candidate["org"],
            candidate_id=candidate["candidate"],
            document_id=candidate["document"],
            outcome=_outcome(),
        )
    )
    # The candidate corrects the employer and confirms it.
    conn.execute(
        "update candidate_work_experience"
        "   set company = 'Analytical Engines PLC', source = 'candidate', confirmed_at = now()"
        " where candidate_id = %s",
        (candidate["candidate"],),
    )

    run(
        persist(
            _SyncConn(conn),
            org_id=candidate["org"],
            candidate_id=candidate["candidate"],
            document_id=candidate["document"],
            outcome=_outcome(),
        )
    )

    rows = conn.execute(
        "select company, source from candidate_work_experience where candidate_id = %s"
        " order by source",
        (candidate["candidate"],),
    ).fetchall()
    companies = {(r["company"], r["source"]) for r in rows}
    assert ("Analytical Engines PLC", "candidate") in companies, "confirmed row was destroyed"
    assert companies == {("Analytical Engines PLC", "candidate")}, "correction was duplicated"


def test_reordered_cv_preserves_corrections_and_adds_new_roles_and_studies(conn, candidate):
    def save(outcome):
        return run(
            persist(
                _SyncConn(conn),
                org_id=candidate["org"],
                candidate_id=candidate["candidate"],
                document_id=candidate["document"],
                outcome=outcome,
            )
        )

    initial = _outcome()
    save(initial)
    conn.execute(
        "update candidate_work_experience set company='Corrected employer',"
        " source='candidate',confirmed_at=now() where candidate_id=%s",
        (candidate["candidate"],),
    )
    conn.execute(
        "update candidate_education set institution='Corrected university',"
        " source='candidate',confirmed_at=now() where candidate_id=%s",
        (candidate["candidate"],),
    )
    resume = initial.resume.model_copy(deep=True)
    resume.work_experience.insert(0, ParsedWorkExperience(company="New employer", title="Lead"))
    resume.education.insert(0, ParsedEducation(institution="New university", degree="MSc"))
    save(_outcome(resume=resume, raw=None))
    work = conn.execute(
        "select company from candidate_work_experience where candidate_id=%s",
        (candidate["candidate"],),
    ).fetchall()
    study = conn.execute(
        "select institution from candidate_education where candidate_id=%s",
        (candidate["candidate"],),
    ).fetchall()
    assert {r["company"] for r in work} == {"Corrected employer", "New employer"}
    assert {r["institution"] for r in study} == {"Corrected university", "New university"}
    # Confirm the new row, whose display position differs from its source index.
    conn.execute(
        "update candidate_work_experience set title='Corrected title',"
        " confirmed_at=now() where company='New employer'"
    )
    save(_outcome(resume=resume, raw=None))
    assert (
        conn.execute(
            "select count(*) n from candidate_work_experience where candidate_id=%s",
            (candidate["candidate"],),
        ).fetchone()["n"]
        == 2
    )


def test_new_job_at_same_position_does_not_displace_reviewed_job(conn, candidate):
    run(
        persist(
            _SyncConn(conn),
            org_id=candidate["org"],
            candidate_id=candidate["candidate"],
            document_id=candidate["document"],
            outcome=_outcome(),
        )
    )
    conn.execute(
        "update candidate_work_experience set confirmed_at=now() where candidate_id=%s",
        (candidate["candidate"],),
    )
    resume = ParsedResume(work_experience=[ParsedWorkExperience(company="Entirely new company")])
    run(
        persist(
            _SyncConn(conn),
            org_id=candidate["org"],
            candidate_id=candidate["candidate"],
            document_id=candidate["document"],
            outcome=_outcome(resume=resume),
        )
    )
    assert (
        conn.execute(
            "select count(*) n from candidate_work_experience where candidate_id=%s",
            (candidate["candidate"],),
        ).fetchone()["n"]
        == 2
    )


def test_reparse_matching_does_not_hide_ambiguous_or_separate_tenures():
    from ats.core.parsing.matching import reviewed_matches

    old = {"company": "Acme Ltd", "title": "Engineer", "start_date": "2020"}
    assert reviewed_matches([dict(old, company="ACME, LIMITED")], [old], work=True) == {0}
    assert reviewed_matches([dict(old, start_date="2025")], [old], work=True) == set()
    assert reviewed_matches([old, old], [old], work=True) == set()
    assert reviewed_matches([old], [old, old], work=True) == set()
    assert reviewed_matches([dict(old, title="Different role")], [old], work=True) == set()
    study = {"institution": "University", "degree": "BSc", "start_date": "2020"}
    assert reviewed_matches([dict(study, degree="MSc")], [study], work=False) == set()


def test_reparse_keeps_corrected_skill_and_distinguishes_c_from_cplusplus(conn, candidate):
    def save(resume):
        run(
            persist(
                _SyncConn(conn),
                org_id=candidate["org"],
                candidate_id=candidate["candidate"],
                document_id=candidate["document"],
                outcome=_outcome(resume=resume),
            )
        )

    save(ParsedResume(skills=["Python", "C++"]))
    corrected = conn.execute(
        "insert into skill(org_id,name) values(%s,'Python 3') returning id", (candidate["org"],)
    ).fetchone()["id"]
    conn.execute(
        "update candidate_skill set skill_id=%s,source='candidate',confirmed_at=now()"
        " where candidate_id=%s and skill_id in(select id from skill where name='Python')",
        (corrected, candidate["candidate"]),
    )
    conn.execute(
        "update candidate_skill set confirmed_at=now() where candidate_id=%s",
        (candidate["candidate"],),
    )
    save(ParsedResume(skills=["C", "PYTHON", "C++", "Rust"]))
    rows = conn.execute(
        "select s.name from candidate_skill cs join skill s on s.id=cs.skill_id"
        " where cs.candidate_id=%s",
        (candidate["candidate"],),
    ).fetchall()
    assert {r["name"] for r in rows} == {"Python 3", "C", "C++", "Rust"}


def test_a_reparse_replaces_unconfirmed_guesses(conn, candidate):
    for _ in range(3):
        run(
            persist(
                _SyncConn(conn),
                org_id=candidate["org"],
                candidate_id=candidate["candidate"],
                document_id=candidate["document"],
                outcome=_outcome(),
            )
        )
    rows = conn.execute(
        "select count(*) n from candidate_work_experience where candidate_id = %s",
        (candidate["candidate"],),
    ).fetchone()
    assert rows["n"] == 1, "unconfirmed parses should not accumulate"


def test_identity_fields_fill_blanks_but_never_overwrite(conn, candidate):
    conn.execute(
        "update candidate set first_name = 'Augusta' where id = %s", (candidate["candidate"],)
    )
    run(
        persist(
            _SyncConn(conn),
            org_id=candidate["org"],
            candidate_id=candidate["candidate"],
            document_id=candidate["document"],
            outcome=_outcome(),
        )
    )
    row = conn.execute(
        "select first_name, current_title from candidate where id = %s",
        (candidate["candidate"],),
    ).fetchone()
    assert row["first_name"] == "Augusta", "an existing value was overwritten"
    assert row["current_title"] == "Principal Engineer", "a blank was not filled"


def test_a_failed_parse_is_recorded_rather_than_lost(conn, candidate):
    run(
        persist(
            _SyncConn(conn),
            org_id=candidate["org"],
            candidate_id=candidate["candidate"],
            document_id=candidate["document"],
            outcome=ParseOutcome(
                status="failed",
                error="The document may be a scan.",
                parser_name="stub",
                parser_version="1.0.0",
            ),
        )
    )
    row = conn.execute(
        "select status, error, confidence from resume_parse where document_id = %s",
        (candidate["document"],),
    ).fetchone()
    assert row["status"] == "failed"
    assert "scan" in row["error"]


def test_a_model_parser_without_an_approved_register_entry_is_refused(conn, candidate):
    """An unapproved model must not run against candidate documents."""
    with pytest.raises(ParserNotRegistered):
        run(
            persist(
                _SyncConn(conn),
                org_id=candidate["org"],
                candidate_id=candidate["candidate"],
                document_id=candidate["document"],
                outcome=_outcome(model_key="claude-opus-5", model_version="1.0.0"),
            )
        )


def test_an_approved_model_parse_lands_in_the_ai_register(conn, candidate):
    conn.execute(
        """
        insert into ai_model (org_id, key, name, provider, version, purpose, risk_tier,
                              is_active, approved_by, approved_at)
        values (%s,'claude-opus-5','Resume parser','anthropic','1.0.0','resume_parse',
                'limited', true, %s, now())
        """,
        (candidate["org"], candidate["user"]),
    )
    run(
        persist(
            _SyncConn(conn),
            org_id=candidate["org"],
            candidate_id=candidate["candidate"],
            document_id=candidate["document"],
            outcome=_outcome(model_key="claude-opus-5", model_version="1.0.0"),
        )
    )
    row = conn.execute(
        """
        select mr.id, mr.status, m.purpose, m.risk_tier
          from resume_parse rp
          join model_run mr on mr.id = rp.model_run_id
          join ai_model m on m.id = mr.ai_model_id
         where rp.document_id = %s and rp.is_current
        """,
        (candidate["document"],),
    ).fetchone()
    assert row is not None, "the parse was not linked to the AI register"
    assert row["purpose"] == "resume_parse"
    # Extraction, not filtering. The high-risk tier is for systems that decide.
    assert row["risk_tier"] == "limited"


def test_profile_exposes_the_source_of_every_value(conn, candidate):
    run(
        persist(
            _SyncConn(conn),
            org_id=candidate["org"],
            candidate_id=candidate["candidate"],
            document_id=candidate["document"],
            outcome=_outcome(),
        )
    )
    result = run(profile(_SyncConn(conn), candidate["candidate"]))
    assert result["work_experience"][0]["source"] == "parsed"
    assert result["skills"][0]["source"] == "parsed"
    assert {e["email"] for e in result["emails"]} == {"ada@example.test"}


# ---------------------------------------------------------------------------
# Confirming and correcting
# ---------------------------------------------------------------------------


def _confirm_all(conn, candidate_id):
    """Mirrors the confirm-all endpoint's statements."""
    for table in ("candidate_work_experience", "candidate_education", "candidate_skill"):
        conn.execute(
            f"update {table} set confirmed_at = now()"  # noqa: S608
            " where candidate_id = %s and source = 'parsed' and confirmed_at is null",
            (candidate_id,),
        )


def test_accepting_a_parsed_value_keeps_it_marked_as_parsed(conn, candidate):
    """Agreement is not authorship.

    Confirming records that a person looked and agreed. It must not rewrite the
    source, because "a machine produced this and someone checked it" and "a
    person entered this" are different facts, and only the first one can be
    audited against the resume.
    """
    run(
        persist(
            _SyncConn(conn),
            org_id=candidate["org"],
            candidate_id=candidate["candidate"],
            document_id=candidate["document"],
            outcome=_outcome(),
        )
    )
    _confirm_all(conn, candidate["candidate"])

    row = conn.execute(
        "select source, confirmed_at from candidate_work_experience where candidate_id = %s",
        (candidate["candidate"],),
    ).fetchone()
    assert row["source"] == "parsed", "confirming must not claim a person authored it"
    assert row["confirmed_at"] is not None


def test_a_confirmed_value_survives_the_next_reparse(conn, candidate):
    """The reason confirming matters at all."""
    run(
        persist(
            _SyncConn(conn),
            org_id=candidate["org"],
            candidate_id=candidate["candidate"],
            document_id=candidate["document"],
            outcome=_outcome(),
        )
    )
    _confirm_all(conn, candidate["candidate"])
    before = conn.execute(
        "select id from candidate_work_experience where candidate_id = %s",
        (candidate["candidate"],),
    ).fetchone()

    run(
        persist(
            _SyncConn(conn),
            org_id=candidate["org"],
            candidate_id=candidate["candidate"],
            document_id=candidate["document"],
            outcome=_outcome(),
        )
    )
    rows = conn.execute(
        "select id from candidate_work_experience where candidate_id = %s",
        (candidate["candidate"],),
    ).fetchall()
    ids = {r["id"] for r in rows}
    assert before["id"] in ids, "a confirmed row was destroyed by a reparse"
    assert len(rows) == 1, "reparsing must not duplicate a reviewed row"


def test_correcting_a_value_makes_it_a_persons_value(conn, candidate):
    """Mirrors the experience patch endpoint."""
    run(
        persist(
            _SyncConn(conn),
            org_id=candidate["org"],
            candidate_id=candidate["candidate"],
            document_id=candidate["document"],
            outcome=_outcome(),
        )
    )
    row = conn.execute(
        "select id from candidate_work_experience where candidate_id = %s",
        (candidate["candidate"],),
    ).fetchone()

    conn.execute(
        "update candidate_work_experience set company = 'Analytical Engines PLC',"
        " source = 'recruiter', confirmed_at = now(), updated_at = now()"
        " where id = %s and candidate_id = %s",
        (row["id"], candidate["candidate"]),
    )

    updated = conn.execute(
        "select company, source, confirmed_at from candidate_work_experience where id = %s",
        (row["id"],),
    ).fetchone()
    assert updated["source"] == "recruiter"
    assert updated["confirmed_at"] is not None

    # And it now survives a reparse, because it is no longer an unreviewed guess.
    run(
        persist(
            _SyncConn(conn),
            org_id=candidate["org"],
            candidate_id=candidate["candidate"],
            document_id=candidate["document"],
            outcome=_outcome(),
        )
    )
    companies = {
        r["company"]
        for r in conn.execute(
            "select company from candidate_work_experience where candidate_id = %s",
            (candidate["candidate"],),
        ).fetchall()
    }
    assert "Analytical Engines PLC" in companies


def test_the_unreviewed_count_is_what_the_interface_shows(conn, candidate):
    run(
        persist(
            _SyncConn(conn),
            org_id=candidate["org"],
            candidate_id=candidate["candidate"],
            document_id=candidate["document"],
            outcome=_outcome(),
        )
    )
    pending = conn.execute(
        """
        select (select count(*) from candidate_work_experience
                 where candidate_id = %(c)s and source = 'parsed' and confirmed_at is null)
             + (select count(*) from candidate_education
                 where candidate_id = %(c)s and source = 'parsed' and confirmed_at is null)
             + (select count(*) from candidate_skill
                 where candidate_id = %(c)s and source = 'parsed' and confirmed_at is null)
          as n
        """,
        {"c": candidate["candidate"]},
    ).fetchone()
    # One role, one qualification, two skills.
    assert pending["n"] == 4

    _confirm_all(conn, candidate["candidate"])
    after = conn.execute(
        "select count(*) n from candidate_skill"
        " where candidate_id = %s and source = 'parsed' and confirmed_at is null",
        (candidate["candidate"],),
    ).fetchone()
    assert after["n"] == 0


def test_heuristic_parser_reads_common_work_and_education_lines():
    from ats.core.parsing.heuristic import _education, _work

    jobs = _work([
        "Data Engineer, Acme Analytics (2021 - present)",
        "Built Python and SQL pipelines into Snowflake.",
        "Senior Engineer at Monzo (Jan 2019 – Mar 2022)",
        "Software Developer | Infosys | 2016 - 2019",
        "Acme Corp 2015-2016",
    ])
    assert [(j.title, j.company, j.start_date, j.end_date, j.is_current) for j in jobs] == [
        ("Data Engineer", "Acme Analytics", "2021", None, True),
        ("Senior Engineer", "Monzo", "2019", "2022", False),
        ("Software Developer", "Infosys", "2016", "2019", False),
        (None, "Acme Corp", "2015", "2016", False),
    ]
    assert jobs[0].description == "Built Python and SQL pipelines into Snowflake."
    # Each point stays its own line; a sentence the PDF wrapped stays whole.
    points = _work([
        "Senior Software Engineer, Flipkart, 2019 - Present",
        "Built payment and order services handling 20k requests",
        "per second",
        "Led migration from MySQL to PostgreSQL with",
        "Kafka-based change capture",
        "• Mentored four engineers",
    ])
    assert points[0].description == (
        "Built payment and order services handling 20k requests per second\n"
        "Led migration from MySQL to PostgreSQL with Kafka-based change capture\n"
        "Mentored four engineers"
    )
    # A year in a sentence is not a job.
    assert _work(["Led a team of five in 2021 to cut costs"]) == []

    schooling = _education([
        "BSc Computer Science, University of Leeds",
        "B.Tech Computer Science, IIT Delhi, 2016",
        "Bachelor of Arts, Oxford",
        "Master's in Design, NID Ahmedabad 2018",
        "Delhi Public School 2010",
        "Enjoys hiking",
    ])
    assert [(e.degree, e.field_of_study, e.institution, e.end_date) for e in schooling] == [
        ("BSc", "Computer Science", "University of Leeds", None),
        ("B.Tech", "Computer Science", "IIT Delhi", "2016"),
        ("Bachelor of Arts", None, "Oxford", None),
        ("Master's", "Design", "NID Ahmedabad", "2018"),
        (None, None, "Delhi Public School", None),
    ]


def test_a_parse_keeps_only_web_links(conn, candidate):
    """A CV can talk an AI parser into any "link"; only http(s) is stored (0133)."""
    outcome = _outcome()
    outcome.resume.links = [
        ParsedLink(kind="website", url="javascript:alert(document.cookie)"),
        ParsedLink(kind="other", url="data:text/html,<script>alert(1)</script>"),
        ParsedLink(kind="github", url="https://github.com/ada"),
    ]
    run(
        persist(
            _SyncConn(conn),
            org_id=candidate["org"],
            candidate_id=candidate["candidate"],
            document_id=candidate["document"],
            outcome=outcome,
        )
    )
    urls = [
        r["url"]
        for r in conn.execute(
            "select url from candidate_link where candidate_id = %s", (candidate["candidate"],)
        ).fetchall()
    ]
    assert urls == ["https://github.com/ada"]
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            "insert into candidate_link (org_id, candidate_id, kind, url)"
            " values (%s, %s, 'other', 'javascript:alert(1)')",
            (candidate["org"], candidate["candidate"]),
        )


def test_jobs_are_read_when_dates_have_their_own_line():
    from ats.core.parsing.heuristic import _work

    jobs = _work([
        "Senior Backend Engineer, Freightly", "Jan 2021 - Present",
        "- Built booking APIs", "- Cut latency by 40 percent",
        "Software Engineer", "Loadstar", "2017 - 2020", "- Go microservices",
    ])
    assert [(j.title, j.company, j.start_date, j.end_date, j.is_current) for j in jobs] == [
        ("Senior Backend Engineer", "Freightly", "2021", None, True),
        ("Software Engineer", "Loadstar", "2017", "2020", False),
    ]
    assert jobs[0].description == "Built booking APIs\nCut latency by 40 percent"


def test_jobs_with_dates_beside_them_read_as_before():
    from ats.core.parsing.heuristic import _work

    jobs = _work(
        ["Engineer at Acme 2019 - 2021", "Ran the platform.", "Analyst, Beta (2016 - 2019)"]
    )
    assert [(j.title, j.company) for j in jobs] == [("Engineer", "Acme"), ("Analyst", "Beta")]
    assert jobs[0].description == "Ran the platform."
