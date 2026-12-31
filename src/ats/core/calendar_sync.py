"""Connected calendars: Google Calendar and Microsoft Outlook, one per member.

A member connects their own calendar with OAuth. openATS then reads when they are
busy, so self-scheduling does not offer a time that clashes with a meeting it
has never heard of. Only start and end times are read.

The OAuth application behind each provider is the organization's own when an
administrator has set one up in Integrations (0070), and otherwise the one the
deployment's environment names.

Tokens are encrypted before they reach the database with `CALENDAR_TOKEN_KEYS`,
so a database dump alone does not open anyone's calendar. The first key
encrypts; every key decrypts, which is how a key is rotated.

A calendar that cannot be read is reported, not treated as fully busy: the
times offered are then what they would be without a connection, and the
recruiter is told whose calendar could not be checked.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import logging
import secrets
import uuid
from base64 import urlsafe_b64encode
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import quote, urlencode

import httpx

from ats.config import settings
from ats.core import installation_keys, sealing
from ats.core.email_config import site_address
from ats.core.scheduling import Interval, merge
from ats.db import Conn

log = logging.getLogger("ats.calendar")

Provider = Literal["google", "microsoft"]
PROVIDERS: tuple[Provider, ...] = ("google", "microsoft")
REQUEST_TTL = dt.timedelta(minutes=10)
# Refresh a little before expiry, so a token does not lapse mid-request.
EXPIRY_MARGIN = dt.timedelta(minutes=2)

GOOGLE_AUTHORIZE = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
GOOGLE_REVOKE = "https://oauth2.googleapis.com/revoke"
GOOGLE_USERINFO = "https://openidconnect.googleapis.com/v1/userinfo"
GOOGLE_FREEBUSY = "https://www.googleapis.com/calendar/v3/freeBusy"
GOOGLE_READ_SCOPES = "openid email https://www.googleapis.com/auth/calendar.freebusy"
GOOGLE_WRITE_SCOPES = GOOGLE_READ_SCOPES + " https://www.googleapis.com/auth/calendar.events"

GRAPH = "https://graph.microsoft.com/v1.0"
MICROSOFT_READ_SCOPES = "openid email offline_access User.Read Calendars.ReadBasic"
MICROSOFT_WRITE_SCOPES = "openid email offline_access User.Read Calendars.ReadWrite"


class CalendarError(Exception):
    """Something a person can act on, said plainly."""


class ConnectionRevoked(CalendarError):
    """The provider no longer honours the stored grant; reconnecting is the fix."""


def http_client() -> httpx.AsyncClient:
    """One place to build the client, so tests can put a fake provider behind it."""
    return httpx.AsyncClient(timeout=10.0)


NAMES: dict[Provider, str] = {"google": "Google Workspace", "microsoft": "Microsoft 365"}


@dataclass(frozen=True, slots=True)
class OAuthClient:
    """The OAuth application calendars are connected through."""

    provider: Provider
    client_id: str
    client_secret: str
    # Microsoft only: whose accounts may sign in.
    tenant: str


def _microsoft_base(client: OAuthClient) -> str:
    return f"https://login.microsoftonline.com/{client.tenant or 'common'}/oauth2/v2.0"


def prerequisite_problem() -> str | None:
    """What the deployment lacks before any calendar can be connected."""
    if not site_address():
        return (
            "Set the site address under Integrations → Email: the provider returns people"
            " there after they connect."
        )
    return None


def server_client(provider: Provider) -> OAuthClient | None:
    """The provider's OAuth application from the environment, if the operator set one."""
    cfg = settings()
    if provider == "google":
        client_id, secret = cfg.google_calendar_client_id, cfg.google_calendar_client_secret
    else:
        client_id, secret = cfg.microsoft_calendar_client_id, cfg.microsoft_calendar_client_secret
    if not (client_id and secret):
        return None
    tenant = (cfg.microsoft_calendar_tenant or "common") if provider == "microsoft" else ""
    return OAuthClient(provider, client_id, secret, tenant)


async def oauth_client(conn: Conn, provider: Provider) -> OAuthClient:
    """The application this organization connects `provider` calendars through.

    An administrator's own setup wins, including one switched off, which turns
    the provider off even where the server configures it. Otherwise the
    server's configuration applies.
    """
    problem = prerequisite_problem()
    if problem:
        raise CalendarError(problem)
    row = await (
        await conn.execute("select * from calendar_provider_client(%s)", (provider,))
    ).fetchone()
    if row is not None:
        if not row["is_enabled"]:
            raise CalendarError(f"{NAMES[provider]} calendars are turned off for this workspace.")
        try:
            secret = sealing.unseal(row["client_secret_ct"], _keys(), "CALENDAR_TOKEN_KEYS")
        except (sealing.KeysUnusable, sealing.CannotOpen) as exc:
            raise CalendarError(
                f"The saved {NAMES[provider]} client secret cannot be decrypted with this"
                " server's keys. An administrator needs to save it again."
            ) from exc
        return OAuthClient(provider, row["client_id"], secret, row["tenant"] or "")
    client = server_client(provider)
    if client is None:
        raise CalendarError(
            f"{NAMES[provider]} calendars are not set up yet. An administrator can set them"
            " up in Integrations, under Calendar."
        )
    return client


async def not_configured_reason(conn: Conn, provider: Provider) -> str | None:
    try:
        await oauth_client(conn, provider)
    except CalendarError as exc:
        return str(exc)
    return None


def redirect_uri(provider: Provider) -> str:
    return f"{site_address()}/api/calendar/callback/{provider}"


# ---------------------------------------------------------------------------
# Encryption at rest
# ---------------------------------------------------------------------------


def _keys() -> str:
    """CALENDAR_TOKEN_KEYS, or a key of openATS's own (see ats.core.installation_keys)."""
    return installation_keys.keys(settings().calendar_token_keys, "calendar")


def seal(value: str) -> str:
    try:
        return sealing.seal(value, _keys(), "CALENDAR_TOKEN_KEYS")
    except sealing.KeysUnusable as exc:
        raise CalendarError(str(exc)) from exc


def unseal(value: str) -> str:
    try:
        return sealing.unseal(value, _keys(), "CALENDAR_TOKEN_KEYS")
    except sealing.KeysUnusable as exc:
        raise CalendarError(str(exc)) from exc
    except sealing.CannotOpen as exc:
        raise ConnectionRevoked(
            "The stored calendar token cannot be decrypted with the configured keys."
        ) from exc


# ---------------------------------------------------------------------------
# Connecting
# ---------------------------------------------------------------------------


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return verifier, urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _state_hash(state: str) -> str:
    return hashlib.sha256(state.encode("utf-8")).hexdigest()


async def begin(conn: Conn, provider: Provider, *, can_write: bool) -> str:
    """Record a one-use request for the signed-in member, and the URL to send them to."""
    client = await oauth_client(conn, provider)
    state = secrets.token_urlsafe(32)
    verifier, challenge = _pkce_pair()
    await conn.execute(
        "insert into calendar_oauth_request (org_id, user_id, provider, state_hash,"
        " code_verifier, can_write, expires_at)"
        " values (current_org_id(), current_user_id(), %s, %s, %s, %s, %s)",
        (provider, _state_hash(state), verifier, can_write, dt.datetime.now(dt.UTC) + REQUEST_TTL),
    )
    common = {
        "response_type": "code",
        "redirect_uri": redirect_uri(provider),
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    if provider == "google":
        query = {
            **common,
            "client_id": client.client_id,
            "scope": GOOGLE_WRITE_SCOPES if can_write else GOOGLE_READ_SCOPES,
            # A refresh token is issued only with offline access, and again
            # on reconnection only when consent is asked for again.
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "false",
        }
        return f"{GOOGLE_AUTHORIZE}?{urlencode(query)}"
    query = {
        **common,
        "client_id": client.client_id,
        "scope": MICROSOFT_WRITE_SCOPES if can_write else MICROSOFT_READ_SCOPES,
        "response_mode": "query",
        "prompt": "select_account",
    }
    return f"{_microsoft_base(client)}/authorize?{urlencode(query)}"


@dataclass(frozen=True, slots=True)
class Grant:
    access_token: str
    refresh_token: str | None
    expires_at: dt.datetime
    scopes: str


def _grant(payload: dict[str, Any], fallback_scopes: str) -> Grant:
    if "access_token" not in payload:
        raise CalendarError("The calendar provider returned no access token.")
    return Grant(
        access_token=str(payload["access_token"]),
        refresh_token=payload.get("refresh_token"),
        expires_at=dt.datetime.now(dt.UTC)
        + dt.timedelta(seconds=int(payload.get("expires_in", 3600))),
        scopes=str(payload.get("scope") or fallback_scopes),
    )


async def _token_request(app: OAuthClient, data: dict[str, str]) -> dict[str, Any]:
    url = GOOGLE_TOKEN if app.provider == "google" else f"{_microsoft_base(app)}/token"
    data = {**data, "client_id": app.client_id, "client_secret": app.client_secret}
    async with http_client() as client:
        try:
            response = await client.post(url, data=data, headers={"Accept": "application/json"})
        except httpx.HTTPError as exc:
            raise CalendarError("The calendar provider could not be reached.") from exc
    if response.status_code == 200:
        payload: dict[str, Any] = response.json()
        return payload
    error = ""
    try:
        error = str(response.json().get("error", ""))
    except ValueError:
        pass
    # The body can echo the code or token; only the error name is kept.
    if error in ("invalid_grant", "unauthorized_client", "invalid_client"):
        raise ConnectionRevoked("The calendar provider no longer accepts this connection.")
    raise CalendarError(
        f"The calendar provider refused the request ({error or response.status_code})."
    )


async def _account_email(provider: Provider, access_token: str) -> str:
    url = GOOGLE_USERINFO if provider == "google" else f"{GRAPH}/me?$select=mail,userPrincipalName"
    async with http_client() as client:
        try:
            response = await client.get(url, headers={"Authorization": f"Bearer {access_token}"})
        except httpx.HTTPError as exc:
            raise CalendarError("The calendar provider could not be reached.") from exc
    if response.status_code != 200:
        raise CalendarError("The calendar provider did not say which account was connected.")
    body = response.json()
    email = (
        body.get("email")
        if provider == "google"
        else body.get("mail") or body.get("userPrincipalName")
    )
    if not email:
        raise CalendarError("The connected account has no email address.")
    return str(email)


def has_calendar_access(provider: Provider, can_write: bool, scopes: str) -> bool:
    """Whether what was granted covers what was asked. People can untick calendar
    access on the consent screen and still come back with a token.
    """
    granted = set(scopes.split())
    if provider == "google":
        needed = {"https://www.googleapis.com/auth/calendar.freebusy"}
        if can_write:
            needed.add("https://www.googleapis.com/auth/calendar.events")
        return needed <= granted
    # Microsoft names scopes with or without the resource prefix.
    names = {scope.rsplit("/", 1)[-1].lower() for scope in granted}
    if can_write:
        return "calendars.readwrite" in names
    return bool(names & {"calendars.readbasic", "calendars.read", "calendars.readwrite"})


async def finish(conn: Conn, provider: Provider, state: str, code: str) -> str:
    """Complete a connection for the signed-in member. Returns the account connected.

    The request must be this member's own, unused and unexpired: a callback
    carried to another person's browser, or replayed, connects nothing.
    """
    request = await (
        await conn.execute(
            "update calendar_oauth_request set consumed_at = now()"
            " where state_hash = %s and provider = %s and user_id = current_user_id()"
            " and org_id = current_org_id() and consumed_at is null and expires_at > now()"
            " returning code_verifier, can_write",
            (_state_hash(state), provider),
        )
    ).fetchone()
    if request is None:
        raise CalendarError(
            "That calendar connection request is unknown, already used or expired. Start again."
        )
    scopes = (
        (GOOGLE_WRITE_SCOPES if request["can_write"] else GOOGLE_READ_SCOPES)
        if provider == "google"
        else (MICROSOFT_WRITE_SCOPES if request["can_write"] else MICROSOFT_READ_SCOPES)
    )
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri(provider),
        "code_verifier": request["code_verifier"],
    }
    if provider == "microsoft":
        data["scope"] = scopes
    grant = _grant(await _token_request(await oauth_client(conn, provider), data), scopes)
    if not grant.refresh_token:
        raise CalendarError(
            "The provider did not grant ongoing access. Remove openATS from the account's"
            " connected apps, then connect again."
        )
    if not has_calendar_access(provider, bool(request["can_write"]), grant.scopes):
        raise CalendarError("Calendar access was not granted. Connect again and allow it.")
    email = await _account_email(provider, grant.access_token)
    await conn.execute(
        "select calendar_connection_save(%s, %s, %s, %s, %s, %s, %s)",
        (
            provider,
            email,
            bool(request["can_write"]),
            grant.scopes,
            seal(grant.refresh_token),
            seal(grant.access_token),
            grant.expires_at,
        ),
    )
    return email


async def revoke(provider: str, refresh_token_ct: str) -> None:
    """Ask the provider to forget the grant, where it offers a way to. Best effort."""
    if provider != "google":
        return
    try:
        token = unseal(refresh_token_ct)
        async with http_client() as client:
            await client.post(GOOGLE_REVOKE, data={"token": token})
    except (CalendarError, httpx.HTTPError):
        log.warning("Could not revoke a Google calendar grant; it was removed locally.")


# ---------------------------------------------------------------------------
# Tokens in use
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class Connection:
    id: uuid.UUID
    user_id: uuid.UUID
    provider: Provider
    account_email: str
    can_write: bool
    refresh_token_ct: str
    access_token_ct: str | None
    access_expires_at: dt.datetime | None


async def connections_for(conn: Conn, user_ids: Sequence[uuid.UUID]) -> list[Connection]:
    rows = await (
        await conn.execute("select * from calendar_tokens_for(%s)", (list(user_ids),))
    ).fetchall()
    return [
        Connection(
            id=row["connection_id"],
            user_id=row["user_id"],
            provider=row["provider"],
            account_email=row["account_email"],
            can_write=row["can_write"],
            refresh_token_ct=row["refresh_token_ct"],
            access_token_ct=row["access_token_ct"],
            access_expires_at=row["access_expires_at"],
        )
        for row in rows
    ]


async def access_token(conn: Conn, connection: Connection) -> str:
    """A usable access token, refreshed and stored when the old one is about to lapse.

    The provider's setup is checked first, even while a token is still valid:
    an administrator switching a provider off stops its calendars at once, not
    an hour later.
    """
    app = await oauth_client(conn, connection.provider)
    now = dt.datetime.now(dt.UTC)
    if (
        connection.access_token_ct
        and connection.access_expires_at
        and connection.access_expires_at - EXPIRY_MARGIN > now
    ):
        return unseal(connection.access_token_ct)
    data = {"grant_type": "refresh_token", "refresh_token": unseal(connection.refresh_token_ct)}
    if connection.provider == "microsoft":
        data["scope"] = MICROSOFT_WRITE_SCOPES if connection.can_write else MICROSOFT_READ_SCOPES
    grant = _grant(await _token_request(app, data), "")
    # Microsoft rotates refresh tokens; Google usually keeps the first.
    refresh_ct = seal(grant.refresh_token) if grant.refresh_token else connection.refresh_token_ct
    access_ct = seal(grant.access_token)
    await conn.execute(
        "select calendar_connection_refreshed(%s, %s, %s, %s)",
        (connection.id, access_ct, grant.expires_at, refresh_ct),
    )
    connection.access_token_ct, connection.access_expires_at = access_ct, grant.expires_at
    connection.refresh_token_ct = refresh_ct
    return grant.access_token


async def record_failure(conn: Conn, connection: Connection, error: CalendarError) -> None:
    await conn.execute(
        "select calendar_connection_failed(%s, %s, %s)",
        (connection.id, str(error)[:300], isinstance(error, ConnectionRevoked)),
    )


# ---------------------------------------------------------------------------
# Writing ATS-owned interview events
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class EventSnapshot:
    sync_id: uuid.UUID
    interview_id: uuid.UUID
    action: Literal["upsert", "delete"]
    remote_event_id: str | None
    title: str
    candidate_name: str | None
    job_title: str
    scheduled_start: dt.datetime | None
    scheduled_end: dt.datetime | None
    timezone: str | None
    location_text: str | None
    video_url: str | None
    # "google_meet" or "teams" when this event hosts the interview's meeting
    # (migration 0107); None for every other panel member's event.
    meeting: str | None = None


@dataclass(frozen=True, slots=True)
class WriteResult:
    remote_event_id: str | None
    meeting_url: str | None = None
    meeting_error: str | None = None


# Google answers a request to add Meet with a status that is usually "success"
# at once, and occasionally "pending" for a moment.
MEET_PENDING_CHECKS = 3
MEET_PENDING_PAUSE_SECONDS = 1.0
TEAMS_UNAVAILABLE = (
    "This Microsoft account cannot make Teams meetings: it needs a work or school account"
    " with Teams."
)


def _meet_request_id(event: EventSnapshot) -> str:
    # The same id every time: Google ignores a create request it has already
    # seen, so updating the event keeps the meeting it made the first time.
    return f"ats-{event.interview_id.hex}"


def _meet_link(payload: dict[str, Any]) -> tuple[str | None, str]:
    """The Meet link in an event, and the conference's status."""
    conference = payload.get("conferenceData") or {}
    status = ((conference.get("createRequest") or {}).get("status") or {}).get("statusCode", "")
    link = payload.get("hangoutLink")
    if not link:
        for entry in conference.get("entryPoints") or []:
            if entry.get("entryPointType") == "video" and entry.get("uri"):
                link = entry["uri"]
                break
    return (str(link) if link else None), str(status)


def _utc(value: dt.datetime) -> str:
    return value.astimezone(dt.UTC).isoformat().replace("+00:00", "Z")


def _event_summary(event: EventSnapshot) -> str:
    who = f" — {event.candidate_name}" if event.candidate_name else ""
    return f"{event.title}{who} ({event.job_title})"


def _description(event: EventSnapshot) -> str:
    lines = ["Interview scheduled in openATS.", f"Role: {event.job_title}"]
    if event.candidate_name:
        lines.append(f"Candidate: {event.candidate_name}")
    if event.video_url:
        lines.extend(("", f"Join: {event.video_url}"))
    return "\n".join(lines)


def _google_event_id(event: EventSnapshot, connection: Connection) -> str:
    # Google permits lowercase base32hex characters. UUID hex is inside that
    # alphabet, and this stable value makes a create safe to repeat after a crash.
    return f"ats{event.interview_id.hex}{connection.id.hex}"


def _google_payload(event: EventSnapshot, connection: Connection) -> dict[str, Any]:
    assert event.scheduled_start is not None
    end = event.scheduled_end or event.scheduled_start + dt.timedelta(hours=1)
    body: dict[str, Any] = {
        "id": _google_event_id(event, connection),
        "summary": _event_summary(event),
        "description": _description(event),
        "start": {"dateTime": _utc(event.scheduled_start)},
        "end": {"dateTime": _utc(end)},
        "visibility": "private",
        "transparency": "opaque",
        "extendedProperties": {"private": {"atsInterviewId": str(event.interview_id)}},
    }
    if event.location_text:
        body["location"] = event.location_text
    if event.meeting == "google_meet":
        body["conferenceData"] = {
            "createRequest": {
                "requestId": _meet_request_id(event),
                "conferenceSolutionKey": {"type": "hangoutsMeet"},
            }
        }
    return body


def _graph_payload(event: EventSnapshot) -> dict[str, Any]:
    assert event.scheduled_start is not None
    end = event.scheduled_end or event.scheduled_start + dt.timedelta(hours=1)

    def graph_time(value: dt.datetime) -> dict[str, str]:
        return {
            "dateTime": value.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%S"),
            "timeZone": "UTC",
        }

    body: dict[str, Any] = {
        "subject": _event_summary(event),
        "body": {"contentType": "text", "content": _description(event)},
        "start": graph_time(event.scheduled_start),
        "end": graph_time(end),
        "showAs": "busy",
        "sensitivity": "private",
        # Graph defines transactionId specifically for retry-safe creates.
        "transactionId": str(event.sync_id),
    }
    if event.location_text:
        body["location"] = {"displayName": event.location_text}
    if event.meeting == "teams":
        body["isOnlineMeeting"] = True
        body["onlineMeetingProvider"] = "teamsForBusiness"
    return body


def _write_error(provider: Provider, response: httpx.Response) -> CalendarError:
    name = "Google Calendar" if provider == "google" else "Outlook"
    if response.status_code in (401, 403):
        return ConnectionRevoked(f"{name} refused permission to write calendar events.")
    return CalendarError(f"{name} could not save the interview ({response.status_code}).")


async def write_event(token: str, connection: Connection, event: EventSnapshot) -> WriteResult:
    """Create/update/delete one private provider event.

    Returns its provider id and, for the event that hosts the interview's
    meeting, the join link or why there is none.
    """
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    async with http_client() as client:
        if connection.provider == "google":
            event_id = event.remote_event_id or _google_event_id(event, connection)
            # conferenceDataVersion=1 lets the request add Meet; without it,
            # Google ignores conference data.
            query = "?sendUpdates=none" + (
                "&conferenceDataVersion=1" if event.meeting == "google_meet" else ""
            )
            url = (
                "https://www.googleapis.com/calendar/v3/calendars/primary/events/"
                f"{quote(event_id, safe='')}{query}"
            )
            if event.action == "delete":
                if not event.remote_event_id:
                    return WriteResult(None)
                response = await client.delete(url, headers=headers)
                if response.status_code in (204, 404, 410):
                    return WriteResult(None)
                raise _write_error(connection.provider, response)
            payload = _google_payload(event, connection)
            if event.remote_event_id:
                response = await client.put(url, json=payload, headers=headers)
            else:
                create_url = (
                    "https://www.googleapis.com/calendar/v3/calendars/primary/events" + query
                )
                response = await client.post(create_url, json=payload, headers=headers)
                # A previous create may have succeeded just before this worker
                # crashed. The deterministic id turns that retry into an update.
                if response.status_code == 409:
                    response = await client.put(url, json=payload, headers=headers)
            if response.status_code not in (200, 201):
                raise _write_error(connection.provider, response)
            saved = response.json()
            remote_id = str(saved.get("id") or event_id)
            if event.meeting != "google_meet":
                return WriteResult(remote_id)
            link, status = _meet_link(saved)
            checks = 0
            while not link and status == "pending" and checks < MEET_PENDING_CHECKS:
                checks += 1
                await asyncio.sleep(MEET_PENDING_PAUSE_SECONDS)
                again = await client.get(url, headers=headers)
                if again.status_code != 200:
                    break
                link, status = _meet_link(again.json())
            if link:
                return WriteResult(remote_id, meeting_url=link)
            reason = (
                "Google is still making the Meet link. Save the interview again in a minute to"
                " add it."
                if status == "pending"
                else "Google Calendar did not add a Meet link. Check that Google Meet is allowed"
                " for this account."
            )
            return WriteResult(remote_id, meeting_error=reason)

        if event.action == "delete":
            if not event.remote_event_id:
                return WriteResult(None)
            response = await client.delete(
                f"{GRAPH}/me/events/{quote(event.remote_event_id, safe='')}", headers=headers
            )
            if response.status_code in (204, 404, 410):
                return WriteResult(None)
            raise _write_error(connection.provider, response)
        payload = _graph_payload(event)
        if event.remote_event_id:
            # transactionId is create-only and immutable in Microsoft Graph.
            payload.pop("transactionId")
            response = await client.patch(
                f"{GRAPH}/me/events/{quote(event.remote_event_id, safe='')}",
                json=payload,
                headers=headers,
            )
        else:
            response = await client.post(
                f"{GRAPH}/me/calendar/events", json=payload, headers=headers
            )
        if response.status_code not in (200, 201):
            raise _write_error(connection.provider, response)
        saved = response.json()
        remote_id = str(saved.get("id") or event.remote_event_id or "")
        if event.meeting != "teams":
            return WriteResult(remote_id)
        link = (saved.get("onlineMeeting") or {}).get("joinUrl")
        if link:
            return WriteResult(remote_id, meeting_url=str(link))
        return WriteResult(remote_id, meeting_error=TEAMS_UNAVAILABLE)


async def remove_written_events(conn: Conn, connection: Connection) -> None:
    """Remove known openATS events before a member disconnects their write grant."""
    in_flight = await (
        await conn.execute(
            "select exists(select 1 from calendar_event_sync"
            " where connection_id = %s and status = 'syncing'"
            " and remote_event_id is null) as found",
            (connection.id,),
        )
    ).fetchone()
    if in_flight and in_flight["found"]:
        raise CalendarError(
            "A calendar event is being saved right now. Wait a moment and disconnect again."
        )
    rows = await (
        await conn.execute(
            "select id, interview_id, remote_event_id from calendar_event_sync"
            " where connection_id = %s and remote_event_id is not null",
            (connection.id,),
        )
    ).fetchall()
    if not rows:
        return
    token = await access_token(conn, connection)
    for row in rows:
        event = EventSnapshot(
            sync_id=row["id"], interview_id=row["interview_id"], action="delete",
            remote_event_id=row["remote_event_id"], title="", candidate_name=None,
            job_title="", scheduled_start=None, scheduled_end=None, timezone=None,
            location_text=None, video_url=None,
        )
        await write_event(token, connection, event)


async def sync_calendar_events(limit: int = 50) -> int:
    """Drain durable calendar writes. Safe for concurrent workers and retries."""
    # Imported here to keep the low-level connection adapter usable without
    # introducing an ats.db module cycle at import time.
    from ats.db import Principal, tenant_tx, unscoped_tx

    async with unscoped_tx() as conn:
        rows = await (
            await conn.execute("select * from claim_calendar_event_sync(%s)", (limit,))
        ).fetchall()

    for row in rows:
        connection = Connection(
            id=row["connection_id"], user_id=row["user_id"], provider=row["provider"],
            account_email=row["account_email"], can_write=row["can_write"],
            refresh_token_ct=row["refresh_token_ct"], access_token_ct=row["access_token_ct"],
            access_expires_at=row["access_expires_at"],
        )
        event = EventSnapshot(
            sync_id=row["sync_id"], interview_id=row["interview_id"], action=row["action"],
            remote_event_id=row["remote_event_id"], title=row["title"],
            candidate_name=row["candidate_name"], job_title=row["job_title"],
            scheduled_start=row["scheduled_start"], scheduled_end=row["scheduled_end"],
            timezone=row["timezone"], location_text=row["location_text"],
            video_url=row["video_url"], meeting=row["meeting"],
        )
        result = WriteResult(None)
        error: CalendarError | None = None
        try:
            async with tenant_tx(Principal(row["org_id"], row["user_id"])) as conn:
                token = await access_token(conn, connection)
            result = await write_event(token, connection, event)
        except CalendarError as exc:
            error = exc
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            log.warning(
                "Writing a %s calendar failed: %s", connection.provider, type(exc).__name__
            )
            error = CalendarError("The calendar event could not be saved just now.")

        async with unscoped_tx() as conn:
            await conn.execute(
                "select finish_calendar_event_sync(%s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    event.sync_id,
                    event.action,
                    error is None,
                    result.remote_event_id,
                    str(error) if error else "",
                    isinstance(error, ConnectionRevoked),
                    result.meeting_url,
                    result.meeting_error,
                ),
            )
    return len(rows)


# ---------------------------------------------------------------------------
# Reading busy time
# ---------------------------------------------------------------------------


def _instant(value: str) -> dt.datetime:
    parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt.UTC)


def _graph_instant(value: dict[str, Any]) -> dt.datetime:
    """Graph returns a zone-less dateTime in the zone it names; UTC was asked for."""
    stamp = str(value["dateTime"])
    head, _, fraction = stamp.partition(".")
    parsed = dt.datetime.fromisoformat(head + ("." + fraction[:6] if fraction else ""))
    return parsed.replace(tzinfo=dt.UTC) if parsed.tzinfo is None else parsed


async def _google_busy(token: str, window: Interval) -> list[Interval]:
    body = {
        "timeMin": window.start.astimezone(dt.UTC).isoformat(),
        "timeMax": window.end.astimezone(dt.UTC).isoformat(),
        "items": [{"id": "primary"}],
    }
    async with http_client() as client:
        response = await client.post(
            GOOGLE_FREEBUSY, json=body, headers={"Authorization": f"Bearer {token}"}
        )
    if response.status_code in (401, 403):
        raise ConnectionRevoked("Google Calendar refused access to this calendar.")
    if response.status_code != 200:
        raise CalendarError(f"Google Calendar did not answer ({response.status_code}).")
    calendar = response.json().get("calendars", {}).get("primary", {})
    if calendar.get("errors"):
        raise CalendarError("Google Calendar could not read the primary calendar.")
    return [Interval(_instant(b["start"]), _instant(b["end"])) for b in calendar.get("busy", [])]


# Out of office and tentative block a time as surely as busy does.
GRAPH_BUSY = {"busy", "oof", "tentative"}


async def _microsoft_busy(token: str, window: Interval) -> list[Interval]:
    query = urlencode(
        {
            "startDateTime": window.start.astimezone(dt.UTC).isoformat(),
            "endDateTime": window.end.astimezone(dt.UTC).isoformat(),
            "$select": "start,end,showAs,isCancelled",
            "$top": "500",
        }
    )
    url: str | None = f"{GRAPH}/me/calendarView?{query}"
    headers = {"Authorization": f"Bearer {token}", "Prefer": 'outlook.timezone="UTC"'}
    blocks: list[Interval] = []
    async with http_client() as client:
        pages = 0
        while url and pages < 10:
            response = await client.get(url, headers=headers)
            if response.status_code in (401, 403):
                raise ConnectionRevoked("Outlook refused access to this calendar.")
            if response.status_code != 200:
                raise CalendarError(f"Outlook did not answer ({response.status_code}).")
            body = response.json()
            for event in body.get("value", []):
                if event.get("isCancelled") or event.get("showAs") not in GRAPH_BUSY:
                    continue
                blocks.append(
                    Interval(_graph_instant(event["start"]), _graph_instant(event["end"]))
                )
            url = body.get("@odata.nextLink")
            pages += 1
    return blocks


@dataclass(slots=True)
class CalendarReading:
    busy: dict[uuid.UUID, list[Interval]] = field(default_factory=dict)
    # Whose connected calendar could not be read, and why.
    unreadable: dict[uuid.UUID, str] = field(default_factory=dict)


async def read_busy(conn: Conn, user_ids: Sequence[uuid.UUID], window: Interval) -> CalendarReading:
    reading = CalendarReading()
    connections = await connections_for(conn, user_ids)
    failures: list[tuple[Connection, CalendarError]] = []

    # Tokens first, one at a time: a refresh writes through this connection.
    tokens: list[tuple[Connection, str]] = []
    for connection in connections:
        try:
            tokens.append((connection, await access_token(conn, connection)))
        except CalendarError as exc:
            failures.append((connection, exc))

    async def read(connection: Connection, token: str) -> list[Interval] | CalendarError:
        reader = _google_busy if connection.provider == "google" else _microsoft_busy
        try:
            return await reader(token, window)
        except CalendarError as exc:
            return exc
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            log.warning("Reading a %s calendar failed: %s", connection.provider, type(exc).__name__)
            return CalendarError("The calendar could not be read just now.")

    # Then every provider at once; nothing here touches the database.
    results = await asyncio.gather(*(read(connection, token) for connection, token in tokens))
    read_ok: list[uuid.UUID] = []
    for (connection, _), result in zip(tokens, results, strict=True):
        if isinstance(result, CalendarError):
            failures.append((connection, result))
        else:
            reading.busy[connection.user_id] = merge(result)
            read_ok.append(connection.id)

    for connection, error in failures:
        reading.unreadable[connection.user_id] = str(error)
        await record_failure(conn, connection, error)
    if read_ok:
        await conn.execute("select calendar_connections_read(%s)", (read_ok,))
    return reading
