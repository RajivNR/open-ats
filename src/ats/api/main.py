"""The FastAPI application."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import cast

import psycopg
from fastapi import APIRouter, FastAPI, Request
from psycopg_pool import PoolTimeout, TooManyRequests
from starlette.responses import JSONResponse, RedirectResponse

from ats import __version__, error_reporting, logs
from ats.api import site
from ats.api.body_limit import BodyLimitMiddleware
from ats.api.routers import (
    access,
    access_roles,
    account_setup,
    administration,
    agencies,
    ai_assist,
    ai_oversight,
    analytics,
    application_questions,
    assignments,
    audit,
    auth,
    automation,
    blind_review,
    bulk_email,
    calendar_connections,
    candidate_activity,
    candidate_bulk,
    candidate_duplicates,
    candidate_imports,
    candidate_intake,
    candidate_management,
    candidate_notes,
    candidate_portal,
    candidate_status,
    candidates,
    careers,
    careers_alerts,
    careers_design,
    communication,
    custom_fields,
    demo,
    diversity,
    email_settings,
    esign,
    experience_survey,
    feedback_summaries,
    hiring_reports,
    hiring_stages,
    hooks,
    inbox,
    integration_status,
    integrations,
    interview_debriefs,
    interview_list,
    interview_loops,
    interview_recordings,
    interviewer_load,
    interviewer_pools,
    interviews,
    job_boards,
    job_templates,
    jobs,
    live,
    mcp,
    messaging,
    offer_letters,
    offer_signing,
    offer_workflow,
    offers,
    onboarding,
    outreach,
    overview,
    passkeys,
    pipeline,
    privacy,
    question_bank,
    rediscover,
    references,
    referrals,
    requisition_approvals,
    saved_searches,
    scheduling,
    scheduling_public,
    scim,
    scorecard_settings,
    sourcing,
    sso,
    sso_settings,
    tags,
    talent_pools,
    texting,
    tracking_links,
    two_factor,
    workflows,
)
from ats.api.security import BrowserSecurityMiddleware
from ats.config import settings
from ats.core import live as live_updates
from ats.core.email_config import load_site_address
from ats.db import Conn, close_pool, open_pool, pending_migrations, pool, unscoped_tx
from ats.demo import DemoReadOnlyMiddleware
from ats.timing import RequestTimingMiddleware
from ats.worker import keep_working

log = logging.getLogger("ats")

logs.configure()
error_reporting.configure("api")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    await open_pool()
    pending = await pending_migrations()
    if pending:
        log.warning(
            "The database is %d migration(s) behind (%s … %s). Pages that need them "
            "will fail until you run: python db/migrate.py",
            len(pending),
            pending[0],
            pending[-1],
        )
    try:
        async with unscoped_tx() as conn:
            await load_site_address(conn)
    except psycopg.Error:
        log.warning("Could not read the site address; emailed links wait until it can be read.")
    # Sending what is queued, reminders, surveys, outreach: the worker's work,
    # done here too unless RUN_WORKER says another process does it.
    stop = asyncio.Event()
    background = asyncio.create_task(
        keep_working(stop, work=settings().run_worker), name="ats-background-work"
    )
    # Change announcements for open pages (0130).
    listener = asyncio.create_task(live_updates.listen(stop), name="ats-live-updates")
    try:
        yield
    finally:
        stop.set()
        for task in (background, listener):
            try:
                await asyncio.wait_for(task, timeout=5)
            except (TimeoutError, asyncio.CancelledError):
                pass
        await close_pool()


app = FastAPI(
    title="openATS",
    version=__version__,
    summary="An open source applicant tracking system.",
    lifespan=lifespan,
    # The React client is generated from this document, so it is part of the
    # build rather than a debugging convenience.
    openapi_url="/openapi.json",
)


app.add_middleware(DemoReadOnlyMiddleware)
app.add_middleware(RequestTimingMiddleware)
app.add_middleware(BrowserSecurityMiddleware)
# Outermost: an oversized body is refused before anything reads it.
app.add_middleware(BodyLimitMiddleware)


@app.exception_handler(psycopg.errors.QueryCanceled)
async def query_timeout(request: Request, exc: psycopg.errors.QueryCanceled) -> JSONResponse:
    return JSONResponse(
        {"detail": "This request took too long. Narrow your search or try again shortly."},
        status_code=504,
    )


@app.exception_handler(scim.ScimError)
async def scim_error(request: Request, exc: scim.ScimError) -> JSONResponse:
    return scim.error_response(exc)


@app.exception_handler(PoolTimeout)
@app.exception_handler(TooManyRequests)
async def database_busy(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(
        {"detail": "The service is busy. Please try again shortly."},
        status_code=503,
        headers={"Retry-After": "2"},
    )


# Everything the application calls lives under /api. The frontend is a
# single-page app served from the same origin, and without a prefix its routes
# and ours would compete for the same paths: /jobs/{id}/board is a screen the
# user navigates to as well as an endpoint the screen calls.
api = APIRouter(prefix="/api")
# Public: no session required. The only unauthenticated surface.
api.include_router(careers_alerts.public)
api.include_router(careers.router)
api.include_router(careers_alerts.router)
api.include_router(candidate_status.router)
api.include_router(job_boards.feeds)
# Public too: a candidate's scheduling link, which carries its own authority.
api.include_router(scheduling_public.public)
# Public too: an offer letter's signing link.
api.include_router(offer_signing.router)
# Public too: the candidate portal, which carries its own session.
api.include_router(candidate_portal.router)
# Public too: the agency portal, which carries its own session.
api.include_router(agencies.portal)
api.include_router(references.portal)
api.include_router(references.public)
api.include_router(assignments.public)
api.include_router(texting.webhooks)
api.include_router(experience_survey.public)
api.include_router(outreach.public)
api.include_router(auth.router)
api.include_router(two_factor.router)
api.include_router(passkeys.router)
api.include_router(account_setup.router)
api.include_router(administration.router)
api.include_router(careers_design.router)
api.include_router(scorecard_settings.router)
api.include_router(question_bank.router)
api.include_router(sso.router)
api.include_router(jobs.router)
api.include_router(jobs.settings_router)
api.include_router(job_templates.router)
api.include_router(requisition_approvals.router)
api.include_router(application_questions.router)
api.include_router(application_questions.library)
api.include_router(jobs.reference)
api.include_router(pipeline.router)
api.include_router(pipeline.applications)
api.include_router(pipeline.reference)
api.include_router(hiring_stages.settings_router)
api.include_router(hiring_stages.job_router)
api.include_router(interview_list.router)
api.include_router(interview_recordings.router)
api.include_router(interview_recordings.settings_router)
# Before the candidates router, whose /candidates/{id}/... paths would otherwise
# be tried first for /candidates/duplicates and /candidates/bulk.
api.include_router(candidate_duplicates.router)
api.include_router(candidate_bulk.router)
api.include_router(candidate_activity.router)
api.include_router(saved_searches.router)
api.include_router(rediscover.router)
api.include_router(interview_debriefs.router)
api.include_router(interview_loops.router)
api.include_router(interviewer_load.router)
api.include_router(offer_workflow.router)
api.include_router(onboarding.router)
api.include_router(candidates.router)
api.include_router(candidate_intake.router)
api.include_router(candidate_notes.router)
api.include_router(candidate_portal.team)
api.include_router(candidate_intake.reference)
api.include_router(messaging.router)
api.include_router(bulk_email.router)
api.include_router(communication.router)
api.include_router(inbox.router)
api.include_router(interviews.router)
api.include_router(interviews.reference)
api.include_router(question_bank.interviews)
api.include_router(interviewer_pools.router)
api.include_router(interviewer_pools.limits)
api.include_router(feedback_summaries.router)
api.include_router(scheduling.router)
api.include_router(scheduling.availability)
api.include_router(calendar_connections.router)
api.include_router(calendar_connections.setup)
api.include_router(offers.router)
api.include_router(offer_letters.router)
# Before workflows, whose /reports/{report} would otherwise take /reports/hiring-plan.
api.include_router(hiring_reports.router)
api.include_router(workflows.router)
api.include_router(analytics.router)
api.include_router(overview.router)
api.include_router(audit.router)
api.include_router(sso_settings.router)
api.include_router(talent_pools.router)
api.include_router(talent_pools.candidate_pools)
api.include_router(tags.router)
api.include_router(tracking_links.router)
api.include_router(job_boards.router)
api.include_router(tags.candidate_tags)
api.include_router(candidate_management.router)
api.include_router(candidate_imports.router)
api.include_router(scim.router)
api.include_router(ai_oversight.router)
api.include_router(privacy.router)
api.include_router(privacy.consent)
api.include_router(referrals.router)
api.include_router(sourcing.router)
api.include_router(agencies.team)
api.include_router(agencies.candidates)
api.include_router(references.router)
api.include_router(references.questions)
api.include_router(assignments.router)
api.include_router(assignments.templates)
api.include_router(texting.router)
api.include_router(esign.router)
api.include_router(hooks.router)
api.include_router(diversity.router)
api.include_router(access.router)
api.include_router(blind_review.router)
api.include_router(custom_fields.router)
api.include_router(ai_assist.router)
api.include_router(live.router)
api.include_router(mcp.router)
api.include_router(access_roles.router)
api.include_router(demo.router)
api.include_router(experience_survey.router)
api.include_router(outreach.router)
api.include_router(outreach.candidate_outreach)
api.include_router(automation.router)
api.include_router(automation.tasks)
api.include_router(integrations.router)
api.include_router(integration_status.router)
api.include_router(email_settings.router)


@api.get("/source", include_in_schema=False)
async def source_code() -> RedirectResponse:
    """The licence's source offer: the app links here, signed in or not."""
    return RedirectResponse(settings().source_code_url, status_code=302)


app.include_router(api)


# Health stays at the root. It is infrastructure, not application API, and
# load balancers expect to find it there.
@app.get("/health", tags=["meta"])
async def health() -> dict[str, str]:
    """Liveness plus a real database round trip, since one without the other lies."""
    async with pool().connection() as raw:
        conn = cast(Conn, raw)
        row = await (await conn.execute("select current_user as role, version()")).fetchone()
    assert row is not None
    version = str(row["version"]).split(",")[0]
    return {"status": "ok", "role": str(row["role"]), "postgres": version}


# Last, because it answers every path nothing above claimed.
@app.get("/ready", include_in_schema=False)
async def ready() -> JSONResponse:
    """Traffic readiness: the database responds and shipped migrations are applied."""
    try:
        async with asyncio.timeout(5):
            async with pool().connection() as conn:
                await conn.execute("select 1")
            pending = await pending_migrations()
            if pending is not None and not pending:
                return JSONResponse({"status": "ready"})
    except (psycopg.Error, PoolTimeout, TooManyRequests, TimeoutError, OSError):
        pass
    return JSONResponse({"status": "not_ready"}, status_code=503)


# Last, because it answers every path nothing above claimed.
app.include_router(site.router)
