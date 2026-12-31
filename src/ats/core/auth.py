"""Passwords and sessions.

Three properties this module is built around, each of which is a common way to
get authentication wrong:

1. A login attempt takes the same time and gives the same answer whether or not
   the email exists. Otherwise the login form is a user-enumeration oracle.
2. The session token is never stored. We keep its SHA-256 and compare hashes, so
   a database dump yields nothing anyone can log in with.
3. Membership is re-checked on every request, not trusted from the session. A
   revoked colleague should lose access when they are revoked, not when their
   session happens to expire.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import secrets
import uuid
from dataclasses import dataclass

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from psycopg.rows import DictRow

from ats.config import settings
from ats.db import Conn, Principal

_hasher = PasswordHasher()

# Compared against when no user matched, so a miss costs the same as a hit.
# Without this the response time alone tells an attacker which emails exist.
_DUMMY_HASH = _hasher.hash("no-such-user-timing-equaliser")

MIN_PASSWORD_LENGTH = 12


class AuthenticationFailed(Exception):
    """Wrong credentials, unknown user, or a locked account.

    Deliberately one exception with one message. Telling the caller which of
    those it was is exactly the leak we are avoiding.
    """


class AccountLocked(Exception):
    def __init__(self, until: dt.datetime) -> None:
        super().__init__(f"Too many failed attempts. Try again after {until.isoformat()}.")
        self.until = until


class SessionInvalid(Exception):
    """No session, or one that is expired, revoked, or no longer a member."""


class WeakPassword(Exception):
    pass


@dataclass(frozen=True, slots=True)
class SessionContext:
    session_id: uuid.UUID
    principal: Principal
    email: str
    full_name: str
    role: str
    can_view_eeo: bool
    expires_at: dt.datetime
    # Set when the caller is an integration using an API key rather than a person.
    api_key_id: uuid.UUID | None = None
    read_only: bool = False


def hash_password(password: str) -> str:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise WeakPassword(
            f"Passwords must be at least {MIN_PASSWORD_LENGTH} characters. "
            "Length is the only property that reliably helps."
        )
    return str(_hasher.hash(password))


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


async def authenticate(conn: Conn, email: str, password: str) -> uuid.UUID:
    """Check an email and password. Returns the user id, or raises.

    Runs the same work on every path so that a wrong email and a wrong password
    are indistinguishable from the outside.
    """
    # Through the SECURITY DEFINER function, not the tables. Migration 0013
    # explains why: the tenant policies on app_user cannot be satisfied before
    # we know who is calling.
    row = await (await conn.execute("select * from auth_credential(%s)", (email,))).fetchone()

    if row is not None and row["credential_id"] is not None:
        # Serialize authentication for this credential, including successful resets.
        locked = await (
            await conn.execute(
                "select failed_attempts, locked_until, secret from user_credential "
                "where id=%s for update",
                (row["credential_id"],),
            )
        ).fetchone()
        if locked is None:
            raise AuthenticationFailed("Those credentials are not valid.")
        row.update(locked)

    if row is not None and row["locked_until"] is not None and row["locked_until"] > _now():
        # The one case worth distinguishing: the account exists and is locked.
        # Saying so is what lets a legitimate user stop guessing and wait.
        raise AccountLocked(row["locked_until"])

    secret = row["secret"] if row and row["secret"] else _DUMMY_HASH
    try:
        _hasher.verify(secret, password)
        verified = True
    except (VerifyMismatchError, InvalidHashError):
        verified = False

    if row is None or not row["is_active"] or row["credential_id"] is None or not verified:
        # A demo's accounts are public; wrong guesses must not lock them out.
        if row is not None and row["credential_id"] is not None and not settings().demo_mode:
            await _record_failure(conn, row["credential_id"], row["failed_attempts"])
        raise AuthenticationFailed("Those credentials are not valid.")

    await conn.execute(
        "update user_credential set failed_attempts = 0, locked_until = null,"
        " last_used_at = now() where id = %s",
        (row["credential_id"],),
    )
    return uuid.UUID(str(row["user_id"]))


async def _record_failure(conn: Conn, credential_id: uuid.UUID, attempts: int) -> None:
    cfg = settings()
    await conn.execute(
        "update user_credential set failed_attempts = failed_attempts + 1,"
        " locked_until = case when failed_attempts + 1 >= %s"
        " then now() + make_interval(mins => %s) else null end where id = %s",
        (cfg.max_failed_logins, cfg.lockout_minutes, credential_id),
    )


async def memberships(conn: Conn, user_id: uuid.UUID) -> list[DictRow]:
    rows = await (await conn.execute("select * from auth_memberships(%s)", (user_id,))).fetchall()
    return list(rows)


async def issue_session(
    conn: Conn,
    user_id: uuid.UUID,
    org_id: uuid.UUID,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> tuple[str, dt.datetime]:
    """Create a session and return the token. This is the only time it exists."""
    cfg = settings()
    allowed = {m["org_id"] for m in await memberships(conn, user_id)}
    if org_id not in allowed:
        raise SessionInvalid("That user is not an active member of that organization.")

    token = secrets.token_urlsafe(32)
    now = _now()
    expires = now + dt.timedelta(days=cfg.session_days)
    idle = now + dt.timedelta(hours=cfg.session_idle_hours)

    await conn.execute(
        """
        insert into user_session (user_id, current_org_id, token_hash, expires_at,
                                  idle_expires_at, ip_address, user_agent)
        values (%s,%s,%s,%s,%s,%s,%s)
        """,
        (user_id, org_id, token_hash(token), expires, idle, ip_address, user_agent),
    )
    return token, expires


async def resolve_session(conn: Conn, token: str) -> SessionContext:
    """Turn a token into a principal, or raise.

    The membership join is what makes this safe to keep cheap: a user removed
    from an organization stops resolving immediately, because the row that
    granted them access is gone from this query.
    """
    if not token:
        raise SessionInvalid("No session token was presented.")

    row = await (
        await conn.execute("select * from auth_session(%s)", (token_hash(token),))
    ).fetchone()

    now = _now()
    if row is None:
        raise SessionInvalid("That session does not exist.")
    if row["revoked_at"] is not None:
        raise SessionInvalid("That session was signed out.")
    if row["expires_at"] <= now or row["idle_expires_at"] <= now:
        raise SessionInvalid("That session has expired.")
    if not row["is_active"]:
        raise SessionInvalid("That account is disabled.")
    if row["role"] is None:
        raise SessionInvalid("That user is no longer a member of this organization.")

    # Sliding idle window. Writing on every request is wasteful, so only extend
    # once the window is meaningfully consumed.
    cfg = settings()
    idle = now + dt.timedelta(hours=cfg.session_idle_hours)
    if (row["idle_expires_at"] - now) < dt.timedelta(hours=cfg.session_idle_hours / 2):
        await conn.execute(
            "update user_session set idle_expires_at = %s, last_seen_at = now() where id = %s",
            (idle, row["session_id"]),
        )

    return SessionContext(
        session_id=uuid.UUID(str(row["session_id"])),
        principal=Principal(
            org_id=uuid.UUID(str(row["current_org_id"])),
            user_id=uuid.UUID(str(row["user_id"])),
        ),
        email=str(row["email"]),
        full_name=str(row["full_name"]),
        role=str(row["role"]),
        can_view_eeo=bool(row["can_view_eeo"]),
        expires_at=row["expires_at"],
    )


API_KEY_PREFIX = "atsk_"

# What an API key may reach. Integrations read and act on hiring data; they do
# not administer the organization, handle data-subject requests, review AI
# output (a human must), or manage credentials, so those are not listed.
API_KEY_PATHS = (
    "/api/jobs",
    "/api/applications",
    "/api/candidates",
    "/api/candidate-options",
    "/api/job-options",
    "/api/reason-codes",
    "/api/members",
    "/api/email-templates",
    "/api/careers",
    "/api/reports",
    # Connectors (Zapier, Make, n8n) subscribing to events: REST hooks.
    "/api/hooks",
    # AI tools connecting over MCP; each tool is an ordinary API call with the same key.
    "/api/mcp",
)
API_KEY_EXACT_PATHS = ("/api/auth/me",)
# Read, never changed, with a key: what needs the member today, interviews and who
# owes feedback, hiring numbers, approvals waiting on them, and candidate replies
# waiting. These answer an AI assistant's questions; acting stays in openATS.
API_KEY_READ_PATHS = (
    "/api/overview",
    "/api/interviews",
    "/api/analytics",
    "/api/approvals",
    "/api/inbox",
)
# Reports that list data-subject requests or people due for erasure stay with administrators.
API_KEY_REFUSED_PATHS = ("/api/reports/data-requests", "/api/reports/retention")


def new_api_key() -> tuple[str, str]:
    """A token and the prefix shown in lists. Only the token's hash is stored."""
    token = API_KEY_PREFIX + secrets.token_urlsafe(32)
    return token, token[: len(API_KEY_PREFIX) + 6]


class ApiKeyRefused(Exception):
    """A valid key used outside what keys may do."""


def api_key_may(path: str, method: str, read_only: bool) -> str | None:
    """None if an API key may make this request, else why not."""
    if any(path == p or path.startswith(p + "/") for p in API_KEY_REFUSED_PATHS):
        return "API keys cannot read privacy reports."
    allowed = path in API_KEY_EXACT_PATHS or any(
        path == p or path.startswith(p + "/") for p in API_KEY_PATHS
    )
    readable = any(path == p or path.startswith(p + "/") for p in API_KEY_READ_PATHS)
    if readable and method not in ("GET", "HEAD", "OPTIONS"):
        return "API keys can read this, not change it."
    if not (allowed or readable):
        return "API keys cannot use this endpoint."
    # MCP speaks in POSTs even to read; each tool's inner API call is checked again.
    if read_only and method not in ("GET", "HEAD", "OPTIONS") and path != "/api/mcp":
        return "This API key is read-only."
    return None


async def resolve_api_key(conn: Conn, token: str) -> SessionContext:
    row = await (
        await conn.execute("select * from auth_api_key(%s)", (token_hash(token),))
    ).fetchone()
    now = _now()
    if row is None:
        raise SessionInvalid("That API key does not exist.")
    if row["revoked_at"] is not None or not row["member_active"]:
        raise SessionInvalid("That API key was revoked.")
    if row["expires_at"] is not None and row["expires_at"] <= now:
        raise SessionInvalid("That API key has expired.")
    await conn.execute("select touch_api_key(%s)", (row["key_id"],))
    return SessionContext(
        session_id=uuid.UUID(str(row["key_id"])),
        principal=Principal(
            org_id=uuid.UUID(str(row["org_id"])), user_id=uuid.UUID(str(row["user_id"]))
        ),
        email="",
        full_name=f"API key: {row['name']}",
        role="admin",
        can_view_eeo=False,
        expires_at=row["expires_at"] or now + dt.timedelta(days=36500),
        api_key_id=uuid.UUID(str(row["key_id"])),
        read_only=row["access"] == "read_only",
    )


async def revoke_session(conn: Conn, token: str, reason: str = "signed out") -> None:
    await conn.execute(
        "update user_session set revoked_at = now(), revoked_reason = %s"
        " where token_hash = %s and revoked_at is null",
        (reason, token_hash(token)),
    )


async def switch_organization(conn: Conn, token: str, org_id: uuid.UUID) -> None:
    """Point an existing session at another organization the user belongs to."""
    context = await resolve_session(conn, token)
    allowed = {m["org_id"] for m in await memberships(conn, context.principal.user_id)}
    if org_id not in allowed:
        raise SessionInvalid("You are not a member of that organization.")
    await conn.execute(
        "update user_session set current_org_id = %s where id = %s",
        (org_id, context.session_id),
    )


async def set_password(conn: Conn, user_id: uuid.UUID, password: str) -> None:
    """Set or replace a password, and sign out everywhere else.

    Revoking existing sessions is the point of changing a password after a
    suspected compromise. Leaving them alive makes the change cosmetic.
    """
    secret = hash_password(password)
    await conn.execute(
        """
        insert into user_credential (user_id, kind, secret) values (%s,'password',%s)
        on conflict (user_id) where kind = 'password'
        do update set secret = excluded.secret, failed_attempts = 0, locked_until = null
        """,
        (user_id, secret),
    )
    await conn.execute(
        "update user_session set revoked_at = now(), revoked_reason = 'password changed'"
        " where user_id = %s and revoked_at is null",
        (user_id,),
    )
