"""Integrations at a glance: what is connected, what is waiting, what needs attention.

Owners and administrators only. Job-board indexing is configured in the
deployment's environment, so this reports it rather than changing it; email,
calendars, single sign-on, API keys and webhooks are changed on their own screens.
"""

from __future__ import annotations

import datetime as dt
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from psycopg.rows import DictRow
from pydantic import BaseModel

from ats.api.deps import Caller, Tx, require_role
from ats.api.routers.calendar_connections import CalendarSetup, _setup
from ats.config import settings
from ats.core import background, transcription
from ats.core.auth import SessionContext
from ats.core.email_config import mail_status, server_config, site_address

Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]
router = APIRouter(prefix="/integrations", tags=["integrations"])


class EmailIntegration(BaseModel):
    outgoing: Literal["smtp", "disabled"]
    # Whose account sends: this organization's own (Integrations → Email) or the server's.
    source: Literal["organization", "server"] | None
    # Whether email can leave now, and if not, why.
    ready: bool
    problem: str | None
    from_address: str | None
    smtp_host: str | None
    incoming: Literal["imap", "disabled"]
    reply_address: str | None
    # Messages and system emails still in the outbox.
    waiting: int
    # Messages that failed or bounced in the last seven days.
    failed_last_week: int
    # Whether background work, which sends what is queued, has run lately.
    background_running: bool


class SsoIntegration(BaseModel):
    providers: int
    active: int
    verified_domains: int


class JobBoardIntegration(BaseModel):
    # The public careers page, as a path on this site.
    careers_path: str
    # Jobs on the careers site, each carrying Google for Jobs markup.
    published_jobs: int
    indexing: Literal["on", "off"]
    # What the deployment lacks for Google's Indexing API, or None.
    indexing_problem: str | None
    notified_last_month: int
    waiting: int
    failed: int
    last_notified_at: dt.datetime | None
    last_error: str | None
    # Whether each board's XML feed is switched on (0082).
    indeed_feed: bool = False
    linkedin_feed: bool = False
    naukri_feed: bool = False


class DeveloperIntegration(BaseModel):
    active_api_keys: int
    active_webhooks: int
    # Deliveries that gave up and wait for someone to retry them.
    failed_deliveries: int


class TranscriptsIntegration(BaseModel):
    # Whether the organization makes transcripts of interview recordings.
    on: bool
    # The first step still missing, under Settings → Interview recording.
    problem: str | None
    # Where recordings are sent, and who chose it: the organization or the server.
    service_host: str | None
    source: Literal["server", "organization"] | None


class VideoMeetingIntegration(BaseModel):
    # Zoom: not set up, working, or failing (with the last error).
    zoom: Literal["unset", "ok", "error"]
    zoom_error: str | None
    jitsi_base_url: str


class TextingIntegration(BaseModel):
    provider: Literal["twilio", "meta"] | None
    sms: bool
    whatsapp: bool
    status: Literal["ok", "error"]
    last_error: str | None


class EsignIntegration(BaseModel):
    on: bool
    status: Literal["ok", "error"]
    last_error: str | None


class IntegrationStatus(BaseModel):
    calendar: CalendarSetup
    email: EmailIntegration
    single_sign_on: SsoIntegration
    job_boards: JobBoardIntegration
    developers: DeveloperIntegration
    transcripts: TranscriptsIntegration
    video_meetings: VideoMeetingIntegration
    texting: TextingIntegration | None = None
    esign: EsignIntegration | None = None


async def _one(conn: Tx, sql: str) -> DictRow:
    row = await (await conn.execute(sql)).fetchone()
    assert row is not None
    return row


@router.get("/status", response_model=IntegrationStatus)
async def integration_status(conn: Tx, caller: Caller, admin: Admin) -> IntegrationStatus:
    cfg = settings()
    source, problem = await mail_status(conn)
    account = await (
        await conn.execute(
            "select smtp_host, from_address::text as from_address from email_setting"
            " where org_id = current_org_id() and enabled"
        )
    ).fetchone()
    server = server_config()
    mail = await _one(
        conn,
        "select"
        " (select count(*) from message where direction = 'outbound' and status = 'queued')"
        " + (select count(*) from system_email where status in ('queued', 'sending')) as waiting,"
        " (select count(*) from message where direction = 'outbound'"
        "   and status in ('failed', 'bounced') and created_at > now() - interval '7 days')"
        "   as failed_last_week",
    )
    sso = await _one(
        conn,
        "select (select count(*) from identity_provider) as providers,"
        " (select count(*) from identity_provider where is_active) as active,"
        " (select count(*) from sso_domain where verified_at is not null) as verified_domains",
    )
    jobs = await _one(
        conn,
        "select (select slug from organization where id = current_org_id()) as slug,"
        " (select count(distinct j.id) from job_posting p join job j on j.id = p.job_id"
        "   join posting_channel ch on ch.id = p.channel_id"
        "  where p.status = 'published' and ch.kind = 'careers_site' and ch.is_active"
        "    and j.status = 'open' and not j.is_confidential) as published_jobs,"
        " (select count(*) from search_notification where status = 'sent'"
        "   and sent_at > now() - interval '30 days') as notified_last_month,"
        " (select count(*) from search_notification where status in ('pending', 'sending'))"
        "   as waiting,"
        " (select count(*) from search_notification where status = 'failed') as failed,"
        " (select max(sent_at) from search_notification) as last_notified_at,"
        " (select last_error from search_notification where status = 'failed'"
        "   order by last_attempt_at desc nulls last limit 1) as last_error,"
        " coalesce((select is_enabled from job_board_feed where board = 'indeed'), false)"
        "   as indeed_feed,"
        " coalesce((select is_enabled from job_board_feed where board = 'linkedin'), false)"
        "   as linkedin_feed,"
        " coalesce((select is_enabled from job_board_feed where board = 'naukri'), false)"
        "   as naukri_feed",
    )
    developers = await _one(
        conn,
        "select (select count(*) from api_key where revoked_at is null"
        "   and (expires_at is null or expires_at > now())) as active_api_keys,"
        " (select count(*) from webhook_endpoint where is_active) as active_webhooks,"
        " (select count(*) from webhook_delivery where status = 'failed') as failed_deliveries",
    )
    indexing_problem = (
        "Set GOOGLE_INDEXING_CREDENTIALS_FILE to a service account key that owns the"
        " careers site in Search Console."
        if not cfg.google_indexing_credentials_file
        else "Set the site address under Integrations → Email: the address candidates reach"
        " the careers site at."
        if not site_address()
        else None
    )
    slug = jobs.pop("slug")
    service, _ = await transcription.chosen_service(conn)
    video = await (
        await conn.execute(
            "select zoom_status, zoom_last_error, jitsi_base_url from video_meeting_setting"
        )
    ).fetchone()
    texting = await (
        await conn.execute(
            "select provider, sms_enabled, whatsapp_enabled, status, last_error"
            " from text_message_setting"
        )
    ).fetchone()
    esign = await (
        await conn.execute("select status, last_error from esign_setting")
    ).fetchone()
    transcripts_on = await (
        await conn.execute("select transcripts from recording_setting(current_org_id())")
    ).fetchone()
    return IntegrationStatus(
        transcripts=TranscriptsIntegration(
            on=bool(transcripts_on and transcripts_on["transcripts"]),
            problem=await transcription.organization_problem(conn),
            service_host=service.host if service else None,
            source=service.source if service else None,
        ),
        calendar=await _setup(conn),
        email=EmailIntegration(
            outgoing="smtp" if source else "disabled",
            source=source,
            ready=problem is None,
            problem=problem,
            from_address=account["from_address"]
            if account
            else server.from_address
            if server
            else None,
            smtp_host=account["smtp_host"] if account else server.host if server else None,
            incoming=cfg.inbound_email_backend,
            reply_address=(cfg.imap_reply_address or None)
            if cfg.inbound_email_backend == "imap"
            else None,
            background_running=background.running(await background.last_ran(conn)),
            **mail,
        ),
        single_sign_on=SsoIntegration(**sso),
        job_boards=JobBoardIntegration(
            careers_path=f"/careers/{slug}",
            indexing="off" if indexing_problem else "on",
            indexing_problem=indexing_problem,
            **jobs,
        ),
        developers=DeveloperIntegration(**developers),
        esign=EsignIntegration(
            on=esign is not None,
            status=esign["status"] if esign else "ok",
            last_error=esign["last_error"] if esign else None,
        ),
        texting=TextingIntegration(
            provider=texting["provider"] if texting else None,
            sms=bool(texting and texting["sms_enabled"]),
            whatsapp=bool(texting and texting["whatsapp_enabled"]),
            status=texting["status"] if texting else "ok",
            last_error=texting["last_error"] if texting else None,
        ),
        video_meetings=VideoMeetingIntegration(
            zoom=video["zoom_status"] if video else "unset",
            zoom_error=video["zoom_last_error"] if video else None,
            jitsi_base_url=video["jitsi_base_url"] if video else "https://meet.jit.si",
        ),
    )
