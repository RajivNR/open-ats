"""The public careers site.

Unauthenticated. This is the only way a candidate enters the system, and until
now there was no way at all: everything else assumed somebody was already in the
database.

The apply flow is two steps on purpose, and the two steps are the product claim.
Upload the resume, get the form back already filled in, correct what the parser
misread, submit. The candidate never transcribes a document they have just
handed over, which the research names as one of the loudest complaints about the
incumbents.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import secrets
import uuid
from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, File, HTTPException, Request, Response, UploadFile, status
from psycopg.rows import DictRow
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, field_validator

from ats.api.uploads import ensure_clean
from ats.config import settings
from ats.core import storage
from ats.core.attribution import Arrival, board_for, source_of, tidy
from ats.core.auth import token_hash
from ats.core.careers_site import (
    PublicOrg,
    image_url,
    public_org,
    site_row,
)
from ats.core.job_posting import Place, job_posting
from ats.core.parsing import get_parser
from ats.core.parsing.documents import validate_document
from ats.core.parsing.store import ParserNotRegistered, ensure_registered, persist
from ats.core.parsing.types import ParsedEducation, ParsedResume, ParsedWorkExperience
from ats.db import Conn, public_tx, unscoped_tx

router = APIRouter(prefix="/careers", tags=["careers"])

DRAFT_TTL = dt.timedelta(hours=2)


class PublicLocation(BaseModel):
    name: str
    city: str | None
    region: str | None
    country_code: str | None


class PublicJob(BaseModel):
    job_id: uuid.UUID
    title: str
    reference: str
    employment_type: str
    is_remote: bool
    # For a remote job these are where its hires may live, not an office.
    locations: list[PublicLocation]
    department: str | None
    # The departments this one sits inside, outermost first, ending with its
    # own name: ["Engineering", "Platform"]. The filter on the jobs list reads
    # it, so choosing "Engineering" there finds the Platform roles too -- a
    # candidate who asks about Engineering means the whole of it (0148).
    department_path: list[str] = Field(default_factory=list)
    salary_min: float | None
    salary_max: float | None
    salary_currency: str | None
    salary_interval: str | None
    published_at: dt.datetime | None


class PublicOption(BaseModel):
    id: str
    label: str


class PublicQuestion(BaseModel):
    """A question as the applicant sees it: never which answers meet a requirement."""

    id: uuid.UUID
    prompt: str
    help_text: str | None
    kind: str
    is_required: bool
    options: list[PublicOption]


class PublicJobDetail(PublicJob):
    body_md: str
    organization: PublicOrg
    # Told before anything is uploaded, not buried in a policy nobody opens.
    ai_notice: str | None
    # schema.org JobPosting for Google for Jobs, embedded by the page as
    # JSON-LD. Absent when the job lacks something Google requires, such as a
    # country, rather than published in a form it would reject.
    structured_data: dict[str, Any] | None
    questions: list[PublicQuestion] = []
    # Whether the form may offer "text me about this application" (0121).
    texts: bool = False


class JobList(BaseModel):
    organization: PublicOrg
    jobs: list[PublicJob]


class Draft(BaseModel):
    draft_token: str
    parse_status: str
    parsed: ParsedResume | None
    # Said plainly, because the candidate is about to check the machine's work.
    notice: str


class Applied(BaseModel):
    application_id: uuid.UUID
    message: str
    # The one-time way into the voluntary equal opportunity survey (0125),
    # when the organization asks one. Separate from the application.
    survey_token: str | None = None


async def _organization(slug: str) -> dict[str, Any]:
    async with unscoped_tx() as conn:
        row = await (
            await conn.execute("select * from careers_organization(%s)", (slug,))
        ).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No careers site at that address.")
    return dict(row)


async def _published(
    conn: Conn, org_id: uuid.UUID, job_id: uuid.UUID | None = None
) -> list[DictRow]:
    return await (
        await conn.execute(
            """
            select j.id as job_id, j.title, j.reference, j.employment_type::text as employment_type,
                   j.is_remote, d.name as department,
                   -- The names it sits under as well as its own, so the filter
                   -- on the list can offer a department and mean everything
                   -- inside it (0148).
                   coalesce(department_path(j.department_id), '{}') as department_path,
                   j.salary_min, j.salary_max, j.salary_currency,
                   j.salary_interval::text as salary_interval,
                   j.experience_min_years, j.experience_max_years,
                   p.published_at, p.body_md,
                   coalesce(
                     jsonb_agg(
                       jsonb_build_object('name', l.name, 'city', l.city,
                                          'region', l.region, 'country_code', l.country_code)
                       order by l.name
                     ) filter (where l.id is not null),
                     '[]'
                   ) as locations
              from job_posting p
              join job j on j.id = p.job_id
              join posting_channel ch on ch.id = p.channel_id
              left join department d on d.id = j.department_id
              left join job_location jl on jl.job_id = j.id
              left join location l on l.id = jl.location_id
             where p.org_id = %s
               and p.status = 'published'
               and ch.kind = 'careers_site' and ch.is_active
               and j.status = 'open'
               -- A confidential requisition is one nobody outside should know
               -- exists, which includes not appearing on the careers site.
               and not j.is_confidential
               and (%s::uuid is null or j.id = %s::uuid)
             group by j.id, d.name, p.published_at, p.body_md
             order by p.published_at desc nulls last
            """,
            (org_id, job_id, job_id),
        )
    ).fetchall()


@router.get("/images/{asset_id}", response_class=Response)
async def careers_image(asset_id: uuid.UUID) -> Response:
    """An image on a careers page: a logo, a banner, a team photo.

    Public by identifier, like the page it appears on. The bytes never change
    for an identifier, so browsers may keep them.
    """
    async with unscoped_tx() as conn:
        row = await (
            await conn.execute("select * from careers_asset_location(%s)", (asset_id,))
        ).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such image.")
    try:
        data = await storage.get_storage().get(row["storage_key"])
    except (FileNotFoundError, KeyError):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such image.") from None
    return Response(
        data,
        media_type=row["content_type"],
        headers={
            "Cache-Control": "public, max-age=31536000, immutable",
            "ETag": f'"{row["checksum_sha256"]}"',
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


@router.get("/{slug}/jobs", response_model=JobList)
async def list_jobs(slug: str) -> JobList:
    org = await _organization(slug)
    async with public_tx(org["org_id"]) as conn:
        rows = await _published(conn, org["org_id"])
        organization = await public_org(conn, org)
    return JobList(
        organization=organization,
        jobs=[PublicJob(**{k: v for k, v in row.items() if k != "body_md"}) for row in rows],
    )


@router.get("/{slug}/jobs/{job_id}", response_model=PublicJobDetail)
async def job_detail(slug: str, job_id: uuid.UUID) -> PublicJobDetail:
    org = await _organization(slug)
    async with public_tx(org["org_id"]) as conn:
        rows = await _published(conn, org["org_id"], job_id)
        if not rows:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "That role is not open.")

        # Whether an AI system reads applications is something an applicant is
        # entitled to know before they apply, not after they are filtered.
        model = await (
            await conn.execute(
                "select name, purpose::text as purpose from ai_model"
                " where is_active and purpose in ('resume_parse','match_score') limit 1",
                (),
            )
        ).fetchone()
        questions = await (
            await conn.execute(
                "select * from careers_job_questions(%s, %s)", (org["org_id"], job_id)
            )
        ).fetchall()
        organization = await public_org(conn, org)
        texting = await (
            await conn.execute("select * from texting_options(%s)", (org["org_id"],))
        ).fetchone()

    notice = None
    if model:
        notice = (
            "Your application is read by an automated system that extracts details "
            "from your CV to save you retyping them. You will be shown what it "
            "found and can correct it before you submit. Any decision to reject "
            "is recorded with a reason and reviewed by a person."
        )

    job = rows[0]
    return PublicJobDetail(
        **job,
        organization=organization,
        ai_notice=notice,
        questions=[PublicQuestion(**row) for row in questions],
        texts=bool(texting and (texting["sms"] or texting["whatsapp"])),
        structured_data=job_posting(
            title=job["title"],
            body_md=job["body_md"],
            published_at=job["published_at"],
            organization=org["name"],
            reference=job["reference"],
            employment_type=job["employment_type"],
            is_remote=job["is_remote"],
            places=[
                Place(
                    city=place["city"],
                    region=place["region"],
                    country_code=place["country_code"],
                )
                for place in job["locations"]
            ],
            salary_min=job["salary_min"],
            salary_max=job["salary_max"],
            salary_currency=job["salary_currency"],
            salary_interval=job["salary_interval"],
        ),
    )


@router.post("/{slug}/draft", response_model=Draft, status_code=status.HTTP_201_CREATED)
async def upload_for_prefill(
    slug: str,
    request: Request,
    file: Annotated[UploadFile, File(description="Your CV or resume.")],
) -> Draft:
    """Step one: take the resume and read it, so the form arrives filled in.

    Nothing is attached to a person yet. If the applicant abandons the form,
    this expires and is deleted rather than becoming a candidate record they
    never asked to create.
    """
    cfg = settings()
    org = await _organization(slug)

    async with public_tx(org["org_id"]) as conn:
        allowed = await (
            await conn.execute(
                "select admit_public_upload(%s) as allowed",
                (request.client.host if request.client else "unknown",),
            )
        ).fetchone()
    if not allowed or not allowed["allowed"]:
        raise HTTPException(429, "Too many uploads. Please try again in a minute.")
    async with public_tx(org["org_id"]) as conn:
        parser = get_parser()
        try:
            await ensure_registered(conn, org["org_id"], parser)
        except ParserNotRegistered:
            raise HTTPException(
                503, "CV extraction is unavailable. You can apply without a CV."
            ) from None

    data = await file.read(cfg.max_upload_bytes + 1)
    if not data:
        raise HTTPException(422, "That file is empty.")
    if len(data) > cfg.max_upload_bytes:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            f"Please keep it under {cfg.max_upload_bytes // (1024 * 1024)}MB.",
        )
    try:
        content_type = await asyncio.to_thread(validate_document, data, file.filename or "")
    except (ValueError, UnicodeError) as exc:
        raise HTTPException(415, str(exc)) from None
    await ensure_clean(data)

    digest = storage.checksum(data)
    key = storage.content_key(
        f"{org['org_id']}/drafts/{uuid.uuid4()}", digest, file.filename or "cv"
    )
    store = storage.get_storage()
    if not await store.exists(key):
        await store.put(key, data, content_type)

    outcome = await parser.parse(data, content_type, file.filename or "cv")
    token = secrets.token_urlsafe(32)

    async with public_tx(org["org_id"]) as conn:
        existing = await (
            await conn.execute(
                "select id from document where org_id = %s and storage_key = %s",
                (org["org_id"], key),
            )
        ).fetchone()
        if existing:
            document_id = existing["id"]
        else:
            created = await (
                await conn.execute(
                    """
                    insert into document (org_id, kind, filename, storage_key, mime_type,
                                          byte_size, checksum_sha256)
                    values (%s,'resume',%s,%s,%s,%s,%s) returning id
                    """,
                    (
                        org["org_id"],
                        file.filename or "cv",
                        key,
                        content_type,
                        len(data),
                        digest,
                    ),
                )
            ).fetchone()
            assert created is not None
            document_id = created["id"]

        await persist(
            conn, org_id=org["org_id"], candidate_id=None, document_id=document_id, outcome=outcome
        )

        await conn.execute(
            """
            insert into careers_draft (org_id, token, document_id, parsed, parse_status,
                                       expires_at, ip_address)
            values (%s,%s,%s,%s,%s,%s,%s)
            """,
            (
                org["org_id"],
                token,
                document_id,
                Jsonb(outcome.resume.model_dump(mode="json")) if outcome.resume else None,
                outcome.status,
                dt.datetime.now(dt.UTC) + DRAFT_TTL,
                request.client.host if request.client else None,
            ),
        )

    return Draft(
        draft_token=token,
        parse_status=outcome.status,
        parsed=outcome.resume,
        notice=(
            "We read your CV to fill this in. Please check it: anything wrong is "
            "our mistake, not yours, and correcting it here is the only place it "
            "gets fixed."
        ),
    )


class Answer(BaseModel):
    question_id: uuid.UUID
    # Text, yes/no, a number, an option id, or a list of option ids.
    value: bool | int | float | str | list[str] | None = None


class ApplyRequest(BaseModel):
    draft_token: str | None = None
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    email: str = Field(min_length=3, max_length=320)
    phone: str | None = Field(default=None, max_length=50)
    # Unticked by default and separate from the application itself. Consent that
    # is bundled or pre-ticked is not consent.
    join_talent_pool: bool = False
    consent_to_processing: bool = False
    # Unticked by default too: may the team text or WhatsApp this number (0121).
    text_consent: bool = False
    # Present only when the candidate reached the review step for an uploaded
    # CV: what they confirmed, edits and removals included. Absent (rather
    # than empty) means the review step never ran, so the raw parse is used
    # as before. This is what distinguishes a candidate-checked entry from an
    # unreviewed machine guess once it lands on the profile.
    work_experience: list[ParsedWorkExperience] | None = None
    education: list[ParsedEducation] | None = None
    skills: list[str] | None = None
    # Answers to the job's questions. A required question left unanswered
    # refuses the whole application, so nothing is half-submitted.
    answers: list[Answer] = Field(default_factory=list, max_length=100)
    # How the applicant reached the careers site, as the page saw it: a
    # tracking link, campaign tags, the site that linked here (0082).
    arrival: Arrival | None = None

    @field_validator("first_name", "last_name")
    @classmethod
    def nonblank_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("A name is required.")
        return value.strip()

    @field_validator("email")
    @classmethod
    def valid_email(cls, value: str) -> str:
        import re

        value = value.strip().lower()
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
            raise ValueError("A valid email address is required.")
        return value


@router.post("/{slug}/jobs/{job_id}/apply", response_model=Applied)
async def apply(slug: str, job_id: uuid.UUID, body: ApplyRequest, request: Request) -> Applied:
    """Step two: the candidate confirms what we read, and applies."""
    if not body.consent_to_processing:
        raise HTTPException(
            422,
            "We cannot process an application without your agreement.",
        )

    org = await _organization(slug)
    email = body.email.strip().lower()

    # Its own transaction, committed before the rest runs, so a rejected
    # request still counts against the limit rather than rolling back with it.
    async with public_tx(org["org_id"]) as conn:
        admitted = await (
            await conn.execute(
                "select admit_public_application(%s) as allowed",
                (f"{org['org_id']}:{request.client.host if request.client else 'unknown'}",),
            )
        ).fetchone()
    if not admitted or not admitted["allowed"]:
        raise HTTPException(429, "Too many applications. Please try again in a minute.")

    async with public_tx(org["org_id"]) as conn:
        if not await _published(conn, org["org_id"], job_id):
            raise HTTPException(404, "That role is not open for applications.")
        document_id: uuid.UUID | None = None
        if body.draft_token:
            draft = await (
                await conn.execute(
                    """
                    update careers_draft set consumed_at = now()
                     where token = %s and consumed_at is null and expires_at > now()
                     returning document_id
                    """,
                    (body.draft_token,),
                )
            ).fetchone()
            if draft is None:
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    "That upload has expired. Please attach your CV again.",
                )
            document_id = draft["document_id"]

        notice = await (
            await conn.execute(
                "select id from privacy_notice where kind = 'privacy'"
                " and effective_from <= now() order by effective_from desc limit 1",
                (),
            )
        ).fetchone()

        try:
            result = await (
                await conn.execute(
                    "select * from careers_apply(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (
                        org["org_id"],
                        job_id,
                        email,
                        body.first_name.strip(),
                        body.last_name.strip(),
                        body.phone,
                        document_id,
                        "Careers site",
                        notice["id"] if notice else None,
                        body.join_talent_pool,
                        request.client.host if request.client else None,
                    ),
                )
            ).fetchone()
        except Exception as exc:  # noqa: BLE001
            if "not open" in str(exc):
                raise HTTPException(
                    status.HTTP_409_CONFLICT, "That role is no longer open."
                ) from None
            raise

        assert result is not None
        if body.text_consent and (body.phone or "").strip():
            await conn.execute(
                "select careers_text_consent(%s, %s, %s)",
                (
                    org["org_id"],
                    result["out_candidate_id"],
                    request.client.host if request.client else None,
                ),
            )
        arrival = body.arrival or Arrival()
        await conn.execute(
            "select careers_attribute(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                org["org_id"],
                result["out_application_id"],
                arrival.link,
                board_for(arrival),
                tidy(arrival.utm_source),
                tidy(arrival.utm_medium),
                tidy(arrival.utm_campaign),
                tidy(arrival.utm_content),
                tidy(arrival.utm_term),
                tidy(arrival.referrer_host),
            ),
        )
        # Counted for careers site analytics, with where they came from (0096).
        await conn.execute(
            "select careers_submitted(%s, %s, %s)",
            (org["org_id"], result["out_application_id"], source_of(body.arrival)),
        )
        try:
            await conn.execute(
                "select careers_record_answers(%s, %s)",
                (
                    result["out_application_id"],
                    Jsonb(
                        [
                            {"question_id": str(a.question_id), "value": a.value}
                            for a in body.answers
                        ]
                    ),
                ),
            )
        except psycopg.errors.CheckViolation as exc:
            # The transaction rolls back, application included.
            raise HTTPException(422, str(exc).splitlines()[0] + ".") from None

        if body.draft_token and result:
            reviewed = (
                body.work_experience is not None
                or body.education is not None
                or body.skills is not None
            )
            corrected = (
                {
                    "work_experience": [item.model_dump() for item in (body.work_experience or [])],
                    "education": [item.model_dump() for item in (body.education or [])],
                    "skills": body.skills or [],
                }
                if reviewed
                else None
            )
            await conn.execute(
                "select careers_adopt_profile(%s,%s,%s)",
                (
                    body.draft_token,
                    result["out_application_id"],
                    Jsonb(corrected) if corrected is not None else None,
                ),
            )

    assert result is not None
    survey_token = secrets.token_urlsafe(32)
    async with unscoped_tx() as conn:
        invited = await (
            await conn.execute(
                "select careers_eeo_invite(%s, %s, %s) as offered",
                (org["org_id"], result["out_application_id"], token_hash(survey_token)),
            )
        ).fetchone()
    return Applied(
        survey_token=survey_token if invited and invited["offered"] else None,
        application_id=uuid.UUID(str(result["out_application_id"])),
        message=(
            "Thank you. A person on the hiring team will read your application; "
            "no one is turned down by a machine."
        ),
    )


class Visit(BaseModel):
    link: str = Field(pattern=r"^[A-Za-z0-9]{8,16}$")


@router.post("/{slug}/visits", status_code=status.HTTP_204_NO_CONTENT)
async def visit(slug: str, body: Visit) -> Response:
    """Someone arrived through a tracking link. The page sends this once per visit."""
    org = await _organization(slug)
    async with public_tx(org["org_id"]) as conn:
        await conn.execute("select careers_track_visit(%s, %s)", (org["org_id"], body.link))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class PageHead(BaseModel):
    """What a careers page says about itself to search engines and link previews."""

    title: str
    description: str | None
    image_path: str | None
    # Set once the organization has proven a domain of its own for the site.
    domain: str | None


async def page_head(slug: str) -> PageHead | None:
    try:
        org = await _organization(slug)
    except HTTPException:
        return None
    async with public_tx(org["org_id"]) as conn:
        row = await site_row(conn, org["org_id"])
    site: dict[str, Any] = dict(row) if row else {}
    image = site.get("share_image_id") or site.get("hero_image_id") or site.get("logo_image_id")
    return PageHead(
        title=site.get("meta_title") or f"Jobs at {org['name']}",
        description=site.get("meta_description") or org.get("careers_intro"),
        image_path=image_url(image),
        domain=str(site["custom_domain"])
        if site.get("custom_domain") and site.get("domain_verified_at")
        else None,
    )


async def slug_for_domain(host: str) -> str | None:
    async with unscoped_tx() as conn:
        row = await (
            await conn.execute("select careers_slug_for_domain(%s) as slug", (host,))
        ).fetchone()
    return str(row["slug"]) if row and row["slug"] else None
