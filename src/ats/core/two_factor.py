"""Two-factor sign-in with an authenticator app.

Codes are time-based one-time passwords (RFC 6238: HMAC-SHA1, six digits, a
thirty-second step), which every common authenticator app produces. Recovery
codes stand in for a lost device.

The properties this module keeps, each a common way to get two-factor wrong:

1. A code works once. The last accepted time step is stored, and only a later
   step is accepted, so a code read over a shoulder or out of a log is spent.
2. Guessing is limited where a correct password cannot reset it. Failures are
   counted against the second factor itself; otherwise an attacker holding the
   password would get fresh guesses with every sign-in.
3. Nothing stored lets anyone sign in. The secret is encrypted with keys the
   database never holds, recovery codes are stored hashed, and a pending
   sign-in is found only by the hash of a cookie.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import re
import secrets
import struct
import uuid
from dataclasses import dataclass
from urllib.parse import quote, urlencode

import segno

from ats.config import settings
from ats.core import installation_keys, sealing
from ats.core.auth import token_hash
from ats.db import Conn

STEP_SECONDS = 30
DIGITS = 6
# One step either side, for a phone clock that is a little out.
DRIFT_STEPS = 1
RECOVERY_CODE_COUNT = 10
CHALLENGE_TTL = dt.timedelta(minutes=5)
CHALLENGE_COOKIE = "ats_two_factor"
# No 0/o, 1/l/i: a code copied from paper should not depend on telling them apart.
_RECOVERY_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
_KEYS_SETTING = "TWO_FACTOR_SECRET_KEYS"


class TwoFactorUnavailable(Exception):
    """The server cannot encrypt or decrypt secrets. The message says what to set."""


class AlreadyEnabled(Exception):
    pass


class NotEnabled(Exception):
    pass


class CodeRejected(Exception):
    """A code that is wrong, already used, or from the wrong kind of factor."""


class TwoFactorLocked(Exception):
    def __init__(self, until: dt.datetime) -> None:
        super().__init__(f"Too many incorrect codes. Try again after {until.isoformat()}.")
        self.until = until


class ChallengeInvalid(Exception):
    """No pending sign-in, or one that expired or was already completed."""


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


# ---------------------------------------------------------------------------
# Codes
# ---------------------------------------------------------------------------


def new_secret() -> str:
    """160 random bits, base32 without padding, as authenticator apps expect."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def step_at(moment: dt.datetime) -> int:
    return int(moment.timestamp()) // STEP_SECONDS


def code_for(secret: str, step: int) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    digest = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = int.from_bytes(digest[offset : offset + 4], "big") & 0x7FFFFFFF
    return str(value % 10**DIGITS).zfill(DIGITS)


def matching_step(
    secret: str, code: str, *, after: int | None, moment: dt.datetime | None = None
) -> int | None:
    """The time step a code belongs to, if it is current and later than `after`."""
    candidate = re.sub(r"\s", "", code)
    if not re.fullmatch(rf"\d{{{DIGITS}}}", candidate):
        return None
    now_step = step_at(moment or _now())
    found = None
    # Check every step in the window, so the time taken does not say which matched.
    for step in range(now_step - DRIFT_STEPS, now_step + DRIFT_STEPS + 1):
        if hmac.compare_digest(code_for(secret, step), candidate) and (
            after is None or step > after
        ):
            found = step
    return found


def looks_like_totp(code: str) -> bool:
    return re.fullmatch(rf"\d{{{DIGITS}}}", re.sub(r"\s", "", code)) is not None


def provisioning_uri(secret: str, account: str) -> str:
    issuer = settings().two_factor_issuer
    label = quote(f"{issuer}:{account}", safe="@:")
    query = urlencode(
        {
            "secret": secret,
            "issuer": issuer,
            "algorithm": "SHA1",
            "digits": DIGITS,
            "period": STEP_SECONDS,
        }
    )
    return f"otpauth://totp/{label}?{query}"


def qr_code(uri: str) -> str:
    """The provisioning URI as an SVG data URI, dark on light for any scanner."""
    return str(segno.make(uri, error="m").svg_data_uri(scale=5, border=2))


def new_recovery_codes() -> list[str]:
    """Ten codes of ten characters: about 49 bits each, typed as xxxxx-xxxxx."""
    codes = []
    for _ in range(RECOVERY_CODE_COUNT):
        raw = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(10))
        codes.append(f"{raw[:5]}-{raw[5:]}")
    return codes


def recovery_code_hash(code: str) -> str:
    return hashlib.sha256(re.sub(r"[^a-z0-9]", "", code.lower()).encode("ascii")).hexdigest()


# ---------------------------------------------------------------------------
# Encryption
# ---------------------------------------------------------------------------


def _keys() -> str:
    """TWO_FACTOR_SECRET_KEYS, or a key of openATS's own (see ats.core.installation_keys)."""
    return installation_keys.keys(settings().two_factor_secret_keys, "two-factor")


def not_configured_reason() -> str | None:
    try:
        sealing.seal("probe", _keys(), _KEYS_SETTING)
    except sealing.KeysUnusable as exc:
        return str(exc)
    return None


def _seal(secret: str) -> str:
    try:
        return sealing.seal(secret, _keys(), _KEYS_SETTING)
    except sealing.KeysUnusable as exc:
        raise TwoFactorUnavailable(str(exc)) from exc


def _unseal(sealed: str) -> str:
    try:
        return sealing.unseal(sealed, _keys(), _KEYS_SETTING)
    except (sealing.KeysUnusable, sealing.CannotOpen) as exc:
        raise TwoFactorUnavailable(str(exc)) from exc


# ---------------------------------------------------------------------------
# A person's own setup
# ---------------------------------------------------------------------------


async def status(conn: Conn, user_id: uuid.UUID) -> dict[str, object]:
    row = await (
        await conn.execute(
            "select t.confirmed_at,"
            " (select count(*) from user_recovery_code r"
            "   where r.user_id = t.user_id and r.used_at is null) as remaining"
            " from user_totp t where t.user_id = %s",
            (user_id,),
        )
    ).fetchone()
    password = await (
        await conn.execute(
            "select exists(select 1 from user_credential where user_id = %s"
            " and kind = 'password') as has_password",
            (user_id,),
        )
    ).fetchone()
    enabled = row is not None and row["confirmed_at"] is not None
    return {
        # Two-factor protects password sign-in; without a password there is nothing to add it to.
        "has_password": bool(password and password["has_password"]),
        "enabled": enabled,
        "enabled_at": row["confirmed_at"] if row else None,
        "recovery_codes_remaining": int(row["remaining"]) if enabled and row else 0,
    }


async def enabled(conn: Conn, user_id: uuid.UUID) -> bool:
    return bool((await status(conn, user_id))["enabled"])


async def begin_setup(conn: Conn, user_id: uuid.UUID) -> str:
    """Store a new, unconfirmed secret and return it. Replaces an unfinished setup."""
    secret = new_secret()
    row = await (
        await conn.execute(
            "insert into user_totp (user_id, secret_ct) values (%s, %s)"
            " on conflict (user_id) do update set secret_ct = excluded.secret_ct,"
            " created_at = now() where user_totp.confirmed_at is null"
            " returning user_id",
            (user_id, _seal(secret)),
        )
    ).fetchone()
    if row is None:
        raise AlreadyEnabled("Two-factor sign-in is already on.")
    return secret


async def confirm_setup(
    conn: Conn, user_id: uuid.UUID, code: str, keep_session: uuid.UUID
) -> list[str]:
    """Check the first code from the app, turn two-factor on, return recovery codes.

    Runs in a tenant transaction: the database function records the change in
    the audit log against the caller's current organization.
    """
    row = await (
        await conn.execute(
            "select secret_ct from user_totp where user_id = %s and confirmed_at is null"
            " for update",
            (user_id,),
        )
    ).fetchone()
    if row is None:
        raise NotEnabled("Start two-factor setup first.")
    step = matching_step(_unseal(row["secret_ct"]), code, after=None)
    if step is None:
        raise CodeRejected("That code does not match. Check the time on your phone and try again.")
    codes = new_recovery_codes()
    await conn.execute(
        "select enable_two_factor(%s, %s, %s)",
        (step, [recovery_code_hash(c) for c in codes], keep_session),
    )
    return codes


async def organization_requires(conn: Conn, org_id: uuid.UUID) -> bool:
    """Whether this organization requires a second factor on password accounts.

    Asked during sign-in, before there is a session or a tenant, so it goes
    through the definer function rather than reading the table.
    """
    row = await (
        await conn.execute("select org_requires_two_factor(%s) as required", (org_id,))
    ).fetchone()
    return bool(row and row["required"])


async def enrol_for_challenge(conn: Conn, challenge: Challenge, code: str) -> list[str]:
    """Turn two-factor on for a pending sign-in, and return the recovery codes.

    The same check as confirm_setup, for someone who has no session yet because
    their organization requires a second factor before one is issued.
    """
    row = await (
        await conn.execute(
            "select secret_ct from user_totp where user_id = %s and confirmed_at is null"
            " for update",
            (challenge.user_id,),
        )
    ).fetchone()
    if row is None:
        raise NotEnabled("Start two-factor setup first.")
    step = matching_step(_unseal(row["secret_ct"]), code, after=None)
    if step is None:
        raise CodeRejected("That code does not match. Check the time on your phone and try again.")
    codes = new_recovery_codes()
    await conn.execute(
        "select enable_two_factor_for_challenge(%s, %s, %s)",
        (challenge.id, step, [recovery_code_hash(c) for c in codes]),
    )
    return codes


async def replace_recovery_codes(conn: Conn) -> list[str]:
    codes = new_recovery_codes()
    await conn.execute(
        "select replace_recovery_codes(%s)", ([recovery_code_hash(c) for c in codes],)
    )
    return codes


async def disable(conn: Conn) -> None:
    await conn.execute("select disable_two_factor()")


# ---------------------------------------------------------------------------
# Checking a second factor
# ---------------------------------------------------------------------------


async def verify(conn: Conn, user_id: uuid.UUID, org_id: uuid.UUID, code: str) -> str:
    """Accept an authenticator code or an unused recovery code, or raise.

    Returns which kind was used. Failures are written in this transaction, so
    the caller must let it commit before turning a failure into an error.
    """
    cfg = settings()
    row = await (
        await conn.execute(
            "select secret_ct, last_used_step, failed_attempts, locked_until from user_totp"
            " where user_id = %s and confirmed_at is not null for update",
            (user_id,),
        )
    ).fetchone()
    if row is None:
        raise NotEnabled("Two-factor sign-in is not on for this account.")
    if row["locked_until"] is not None and row["locked_until"] > _now():
        raise TwoFactorLocked(row["locked_until"])

    kind: str | None = None
    if looks_like_totp(code):
        step = matching_step(_unseal(row["secret_ct"]), code, after=row["last_used_step"])
        if step is not None:
            await conn.execute(
                "update user_totp set last_used_step = %s, failed_attempts = 0,"
                " locked_until = null where user_id = %s",
                (step, user_id),
            )
            kind = "authenticator"
    else:
        remaining = await (
            await conn.execute(
                "select use_recovery_code(%s, %s, %s) as remaining",
                (user_id, org_id, recovery_code_hash(code)),
            )
        ).fetchone()
        if remaining is not None and remaining["remaining"] is not None:
            await conn.execute(
                "update user_totp set failed_attempts = 0, locked_until = null where user_id = %s",
                (user_id,),
            )
            kind = "recovery_code"

    if kind is None:
        await conn.execute(
            # The lock is set and checked with the same clock.
            "update user_totp set failed_attempts = failed_attempts + 1,"
            " locked_until = case when failed_attempts + 1 >= %s"
            " then %s else null end where user_id = %s",
            (
                cfg.max_failed_logins,
                _now() + dt.timedelta(minutes=cfg.lockout_minutes),
                user_id,
            ),
        )
        raise CodeRejected("That code is not valid.")
    return kind


# ---------------------------------------------------------------------------
# Pending sign-ins
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Challenge:
    id: uuid.UUID
    user_id: uuid.UUID
    org_id: uuid.UUID


async def start_challenge(conn: Conn, user_id: uuid.UUID, org_id: uuid.UUID) -> str:
    """Record a correct password awaiting its second factor. Returns the cookie token."""
    token = secrets.token_urlsafe(32)
    # A new sign-in replaces any unfinished one, so only the latest browser can complete.
    await conn.execute(
        "update two_factor_challenge set consumed_at = now()"
        " where user_id = %s and consumed_at is null",
        (user_id,),
    )
    await conn.execute(
        "insert into two_factor_challenge (user_id, chosen_org_id, token_hash, expires_at)"
        " values (%s, %s, %s, %s)",
        (user_id, org_id, token_hash(token), _now() + CHALLENGE_TTL),
    )
    return token


async def open_challenge(conn: Conn, token: str) -> Challenge:
    row = await (
        await conn.execute(
            "select id, user_id, chosen_org_id from two_factor_challenge"
            " where token_hash = %s and consumed_at is null and expires_at > %s for update",
            (token_hash(token), _now()),
        )
    ).fetchone()
    if row is None:
        raise ChallengeInvalid("That sign-in expired. Enter your password again.")
    return Challenge(
        id=uuid.UUID(str(row["id"])),
        user_id=uuid.UUID(str(row["user_id"])),
        org_id=uuid.UUID(str(row["chosen_org_id"])),
    )


async def complete_challenge(conn: Conn, challenge: Challenge) -> None:
    await conn.execute(
        "update two_factor_challenge set consumed_at = now() where id = %s", (challenge.id,)
    )


async def reset_member(conn: Conn, user_id: uuid.UUID) -> None:
    await conn.execute("select reset_member_two_factor(%s)", (user_id,))
