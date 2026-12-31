"""Calendars: a member's own connection, and the organization's provider setup.

Connecting sends the member to Google or Microsoft and back. The return trip is
completed only in the session that started it, once, within ten minutes.

Owners and administrators set up each provider under Integrations: the OAuth
application the organization registered with Google Workspace or Microsoft
365. The client secret is write-only; the screen shows only that one is saved.
Without a setup, the deployment's environment configuration applies.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from typing import Annotated, Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from ats.api.deps import Caller, Tx, current_session, require_role
from ats.core import calendar_sync
from ats.core.auth import SessionContext
from ats.core.calendar_sync import NAMES, PROVIDERS, CalendarError, Provider
from ats.core.email_config import site_address
from ats.db import tenant_tx

Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]
router = APIRouter(prefix="/calendar", tags=["calendar"])
setup = APIRouter(prefix="/integrations/calendar", tags=["calendar"])

# Where the provider returns people, and where the connection is managed.
RETURN_PATH = "/integrations/calendar"


class ProviderOption(BaseModel):
    provider: Provider
    available: bool
    # What an operator has to configure, when the provider is not available.
    reason: str | None


class ConnectionRow(BaseModel):
    id: uuid.UUID
    provider: Provider
    account_email: str
    can_write: bool
    status: Literal["active", "error", "revoked"]
    last_error: str | None
    last_error_at: dt.datetime | None
    last_read_at: dt.datetime | None
    last_write_at: dt.datetime | None
    pending_writes: int
    failed_writes: int
    created_at: dt.datetime


class CalendarSettings(BaseModel):
    providers: list[ProviderOption]
    connection: ConnectionRow | None


class ConnectRequest(BaseModel):
    # Also write interviews into the calendar, not only read busy time.
    can_write: bool = False


class ConnectStart(BaseModel):
    url: str


def _provider(name: str) -> Provider:
    for provider in PROVIDERS:
        if provider == name:
            return provider
    raise HTTPException(404, "No such calendar provider.")


@router.get("/me", response_model=CalendarSettings)
async def my_calendar(conn: Tx, caller: Caller) -> CalendarSettings:
    row = await (
        await conn.execute(
            "select id, provider::text as provider, account_email, can_write,"
            " status::text as status, last_error, last_error_at, last_read_at, last_write_at,"
            " created_at,"
            " (select count(*) from calendar_event_sync s where s.connection_id=c.id"
            "   and s.status in ('pending','syncing')) as pending_writes,"
            " (select count(*) from calendar_event_sync s where s.connection_id=c.id"
            "   and s.status='failed') as failed_writes"
            " from calendar_connection c where user_id = %s",
            (caller.user_id,),
        )
    ).fetchone()
    options = []
    for provider in PROVIDERS:
        reason = await calendar_sync.not_configured_reason(conn, provider)
        options.append(ProviderOption(provider=provider, available=reason is None, reason=reason))
    return CalendarSettings(providers=options, connection=ConnectionRow(**row) if row else None)


@router.post("/connect/{provider}", response_model=ConnectStart)
async def connect(provider: str, body: ConnectRequest, conn: Tx, caller: Caller) -> ConnectStart:
    """Where to send the browser. A POST, so another site cannot start a connection."""
    try:
        url = await calendar_sync.begin(conn, _provider(provider), can_write=body.can_write)
    except CalendarError as exc:
        raise HTTPException(409, str(exc)) from None
    return ConnectStart(url=url)


def _back(outcome: str, message: str | None = None) -> RedirectResponse:
    query = {"calendar": outcome, **({"message": message} if message else {})}
    return RedirectResponse(
        f"{RETURN_PATH}?{urlencode(query)}", status_code=status.HTTP_303_SEE_OTHER
    )


@router.get("/callback/{provider}", include_in_schema=False)
async def callback(
    provider: str,
    request: Request,
    state: str = "",
    code: str = "",
    error: str = "",
) -> RedirectResponse:
    """Where the provider returns the browser: back to Integrations, saying what happened."""
    chosen = _provider(provider)
    try:
        session = await current_session(request)
    except HTTPException:
        return _back(
            "error", "Sign in to openATS in this browser, then connect your calendar again."
        )
    if error or not code or not state:
        return _back(
            "error",
            "The calendar connection was cancelled."
            if error == "access_denied"
            else "The calendar provider did not complete the connection.",
        )
    try:
        async with tenant_tx(session.principal) as conn:
            email = await calendar_sync.finish(conn, chosen, state, code)
    except CalendarError as exc:
        return _back("error", str(exc))
    return _back("connected", email)


@router.delete("/me", status_code=status.HTTP_204_NO_CONTENT)
async def disconnect(caller: Caller) -> Response:
    """Remove the connection, and ask the provider to forget the grant where it can.

    A member can always disconnect. Where the provider has been switched off or
    withdrawn access, openATS cannot reach the calendar to remove its events, so it
    only forgets the connection.
    """
    async with tenant_tx(caller) as conn:
        row = await (
            await conn.execute(
                "select c.id, t.provider, t.refresh_token_ct from calendar_connection c"
                " cross join lateral calendar_connection_take(c.id) t where c.user_id = %s",
                (caller.user_id,),
            )
        ).fetchone()
        if row is None:
            raise HTTPException(404, "No calendar is connected.")
        usable = await calendar_sync.connections_for(conn, [caller.user_id])
        connection = next((item for item in usable if item.id == row["id"]), None)
        if (
            connection
            and connection.can_write
            and await calendar_sync.not_configured_reason(conn, connection.provider) is None
        ):
            try:
                await calendar_sync.remove_written_events(conn, connection)
            except CalendarError as exc:
                raise HTTPException(
                    409,
                    "openATS could not remove its calendar events, so the connection was kept: "
                    f"{exc}",
                ) from None
        await conn.execute("delete from calendar_connection where id = %s", (row["id"],))
    await calendar_sync.revoke(row["provider"], row["refresh_token_ct"])
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------------------
# The organization's provider setup (Integrations → Calendar)
# ---------------------------------------------------------------------------

GOOGLE_CLIENT_ID = re.compile(r"^[A-Za-z0-9-]+\.apps\.googleusercontent\.com$")
MICROSOFT_CLIENT_ID = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


class CalendarProviderSetup(BaseModel):
    provider: Provider
    name: str
    # Whose OAuth application is used: this workspace's own, the server's, or none yet.
    source: Literal["workspace", "server", "none"]
    is_enabled: bool
    client_id: str | None
    secret_saved: bool
    tenant: str | None
    # What to register with the provider as the redirect URI.
    redirect_uri: str | None
    connected_members: int
    # Why members cannot connect right now, or None when they can.
    problem: str | None
    updated_at: dt.datetime | None


class CalendarSetup(BaseModel):
    # What the deployment lacks before any calendar can be connected, or None.
    prerequisite: str | None
    providers: list[CalendarProviderSetup]


class CalendarProviderInput(BaseModel):
    client_id: str = Field(min_length=1, max_length=300)
    # Write-only. Leave out to keep what is saved.
    client_secret: str | None = Field(default=None, max_length=2000)
    # Microsoft only. 'organizations' admits any work or school account.
    tenant: str | None = Field(default=None, max_length=100)
    is_enabled: bool = True


async def _setup(conn: Tx) -> CalendarSetup:
    rows = {
        row["provider"]: row
        for row in await (
            await conn.execute(
                "select provider::text as provider, is_enabled, client_id, tenant, updated_at"
                " from calendar_provider_setting"
            )
        ).fetchall()
    }
    counts = {
        row["provider"]: row["n"]
        for row in await (
            await conn.execute(
                "select provider::text as provider, count(*) as n from calendar_connection"
                " group by provider"
            )
        ).fetchall()
    }
    views = []
    for provider in PROVIDERS:
        row = rows.get(provider)
        server = calendar_sync.server_client(provider)
        views.append(
            CalendarProviderSetup(
                provider=provider,
                name=NAMES[provider],
                source="workspace" if row else "server" if server else "none",
                is_enabled=row["is_enabled"] if row else server is not None,
                client_id=row["client_id"] if row else server.client_id if server else None,
                secret_saved=row is not None,
                tenant=(row["tenant"] if row else server.tenant if server else None)
                if provider == "microsoft"
                else None,
                redirect_uri=calendar_sync.redirect_uri(provider) if site_address() else None,
                connected_members=counts.get(provider, 0),
                problem=await calendar_sync.not_configured_reason(conn, provider),
                updated_at=row["updated_at"] if row else None,
            )
        )
    return CalendarSetup(prerequisite=calendar_sync.prerequisite_problem(), providers=views)


@setup.get("", response_model=CalendarSetup)
async def calendar_setup(conn: Tx, caller: Caller, admin: Admin) -> CalendarSetup:
    return await _setup(conn)


@setup.put("/{provider}", response_model=CalendarSetup)
async def save_calendar_provider(
    provider: str, body: CalendarProviderInput, conn: Tx, caller: Caller, admin: Admin
) -> CalendarSetup:
    """Set up, change, or switch a provider on or off for this organization.

    A new client ID needs its secret with it: a secret kept from the previous
    application would only fail later, when someone tries to connect.
    """
    chosen = _provider(provider)
    problem = calendar_sync.prerequisite_problem()
    if problem:
        raise HTTPException(409, problem)
    client_id = body.client_id.strip()
    if chosen == "google" and not GOOGLE_CLIENT_ID.match(client_id):
        raise HTTPException(
            422,
            "A Google client ID ends in .apps.googleusercontent.com. Copy it from Google Cloud.",
        )
    if chosen == "microsoft" and not MICROSOFT_CLIENT_ID.match(client_id):
        raise HTTPException(
            422,
            "A Microsoft client ID is the application (client) ID, a GUID such as"
            " 1a2b3c4d-0000-0000-0000-000000000000.",
        )
    tenant = None
    if chosen == "microsoft":
        tenant = (body.tenant or "").strip() or "organizations"
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,99}", tenant):
            raise HTTPException(
                422, "Use 'organizations', 'common', or your directory's tenant ID or domain."
            )
    secret = (body.client_secret or "").strip()

    saved = await (
        await conn.execute(
            "select client_id from calendar_provider_setting where provider = %s", (chosen,)
        )
    ).fetchone()
    if not secret and (saved is None or saved["client_id"] != client_id):
        raise HTTPException(
            422,
            "Paste the client secret."
            if saved is None
            else "A new client ID needs its client secret too.",
        )
    values: dict[str, object] = {
        "is_enabled": body.is_enabled,
        "client_id": client_id,
        "tenant": tenant,
    }
    if secret:
        try:
            values["client_secret_ct"] = calendar_sync.seal(secret)
        except CalendarError as exc:
            raise HTTPException(409, str(exc)) from None
    if saved is None:
        await conn.execute(
            "insert into calendar_provider_setting (org_id, provider, is_enabled, client_id,"
            " client_secret_ct, tenant, updated_by)"
            " values (current_org_id(), %s, %s, %s, %s, %s, current_user_id())",
            (chosen, body.is_enabled, client_id, values["client_secret_ct"], tenant),
        )
    else:
        columns = ", ".join(f"{name} = %({name})s" for name in values)
        await conn.execute(
            f"update calendar_provider_setting set {columns}, updated_by = current_user_id()"  # noqa: S608
            " where provider = %(provider)s",
            {**values, "provider": chosen},
        )
    return await _setup(conn)


@setup.delete("/{provider}", response_model=CalendarSetup)
async def remove_calendar_provider(
    provider: str, conn: Tx, caller: Caller, admin: Admin
) -> CalendarSetup:
    """Forget this organization's own setup. The server's configuration, if any, applies again."""
    removed = await (
        await conn.execute(
            "delete from calendar_provider_setting where provider = %s returning id",
            (_provider(provider),),
        )
    ).fetchone()
    if removed is None:
        raise HTTPException(404, "This provider has no setup of this workspace's own.")
    return await _setup(conn)
