"""Two-factor sign-in: finishing a sign-in, and each person's own setup.

Every change asks for the password again, and turning it off or replacing
recovery codes also asks for a current code. A session left open on a shared
computer should not be enough to remove the protection from the account.
"""

from __future__ import annotations

import datetime as dt

import psycopg
from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from ats.api.deps import Session
from ats.api.routers.auth import Identity, authenticate_committed, open_session, two_factor_cookie
from ats.core import two_factor
from ats.core.auth import SessionContext
from ats.db import tenant_tx, unscoped_tx

router = APIRouter(prefix="/auth", tags=["auth"])

_FAILURES = (
    two_factor.CodeRejected,
    two_factor.TwoFactorLocked,
    two_factor.TwoFactorUnavailable,
    two_factor.NotEnabled,
    two_factor.ChallengeInvalid,
)


def _refusal(exc: Exception) -> HTTPException:
    if isinstance(exc, two_factor.TwoFactorLocked):
        return HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, str(exc))
    if isinstance(exc, two_factor.ChallengeInvalid):
        return HTTPException(
            status.HTTP_401_UNAUTHORIZED, {"code": "two_factor_expired", "message": str(exc)}
        )
    if isinstance(exc, two_factor.TwoFactorUnavailable):
        return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc))
    if isinstance(exc, (two_factor.NotEnabled, two_factor.AlreadyEnabled)):
        return HTTPException(status.HTTP_409_CONFLICT, str(exc))
    return HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc))


def _require_person(session: SessionContext) -> None:
    if session.api_key_id is not None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "API keys cannot manage two-factor sign-in.")


class CodeBody(BaseModel):
    # An authenticator code (six digits) or a recovery code (xxxxx-xxxxx).
    code: str = Field(min_length=6, max_length=32)


@router.post("/login/two-factor", response_model=Identity)
async def finish_login(body: CodeBody, request: Request, response: Response) -> Identity:
    """Finish a sign-in with a code, from the browser that entered the password."""
    token = request.cookies.get(two_factor.CHALLENGE_COOKIE)
    if not token:
        raise _refusal(two_factor.ChallengeInvalid("Enter your password again."))
    failure: Exception | None = None
    identity: Identity | None = None
    # One transaction, so failures commit with the refusal and a success spends
    # the code, completes the pending sign-in and issues the session together.
    async with unscoped_tx() as conn:
        try:
            challenge = await two_factor.open_challenge(conn, token)
            await two_factor.verify(conn, challenge.user_id, challenge.org_id, body.code)
            await two_factor.complete_challenge(conn, challenge)
            identity = await open_session(
                conn, challenge.user_id, challenge.org_id, request, response
            )
        except _FAILURES as exc:
            failure = exc
    if failure is not None:
        raise _refusal(failure)
    assert identity is not None
    response.delete_cookie(**two_factor_cookie(None))  # type: ignore[arg-type]
    return identity


class TwoFactorStatus(BaseModel):
    # Whether the server can store secrets at all; false until an operator sets keys.
    available: bool
    unavailable_reason: str | None
    # False for someone who signs in only through single sign-on.
    has_password: bool
    enabled: bool
    enabled_at: dt.datetime | None
    recovery_codes_remaining: int


@router.get("/two-factor", response_model=TwoFactorStatus)
async def get_status(session: Session) -> TwoFactorStatus:
    _require_person(session)
    reason = two_factor.not_configured_reason()
    async with unscoped_tx() as conn:
        current = await two_factor.status(conn, session.principal.user_id)
    return TwoFactorStatus.model_validate(
        {"available": reason is None, "unavailable_reason": reason, **current}
    )


class PasswordBody(BaseModel):
    password: str = Field(min_length=1, max_length=1024)


class SetupStarted(BaseModel):
    secret: str
    otpauth_uri: str
    qr_code: str


@router.post("/two-factor/setup", response_model=SetupStarted)
async def start_setup(body: PasswordBody, session: Session) -> SetupStarted:
    """A new secret to add to an authenticator app. Nothing changes until it is confirmed."""
    _require_person(session)
    await authenticate_committed(session.email, body.password)
    async with unscoped_tx() as conn:
        try:
            secret = await two_factor.begin_setup(conn, session.principal.user_id)
        except (two_factor.AlreadyEnabled, two_factor.TwoFactorUnavailable) as exc:
            raise _refusal(exc) from None
    uri = two_factor.provisioning_uri(secret, session.email)
    return SetupStarted(secret=secret, otpauth_uri=uri, qr_code=two_factor.qr_code(uri))


class RecoveryCodes(BaseModel):
    # Shown once. Only their hashes are kept.
    recovery_codes: list[str]


@router.post("/two-factor/confirm", response_model=RecoveryCodes)
async def confirm_setup(body: CodeBody, session: Session) -> RecoveryCodes:
    """Turn two-factor on with the first code from the app. Signs out other sessions."""
    _require_person(session)
    async with tenant_tx(session.principal) as conn:
        try:
            codes = await two_factor.confirm_setup(
                conn, session.principal.user_id, body.code, session.session_id
            )
        except _FAILURES as exc:
            raise _refusal(exc) from None
    return RecoveryCodes(recovery_codes=codes)


class PasswordAndCode(BaseModel):
    password: str = Field(min_length=1, max_length=1024)
    code: str = Field(min_length=6, max_length=32)


async def _checked(session: SessionContext, body: PasswordAndCode) -> None:
    """Password, then a current code, committing a failed code before refusing."""
    await authenticate_committed(session.email, body.password)
    failure: Exception | None = None
    async with unscoped_tx() as conn:
        try:
            await two_factor.verify(
                conn, session.principal.user_id, session.principal.org_id, body.code
            )
        except _FAILURES as exc:
            failure = exc
    if failure is not None:
        raise _refusal(failure)


@router.post("/two-factor/recovery-codes", response_model=RecoveryCodes)
async def replace_recovery_codes(body: PasswordAndCode, session: Session) -> RecoveryCodes:
    """New recovery codes. Every earlier code stops working."""
    _require_person(session)
    await _checked(session, body)
    async with tenant_tx(session.principal) as conn:
        codes = await two_factor.replace_recovery_codes(conn)
    return RecoveryCodes(recovery_codes=codes)


@router.post("/two-factor/disable", status_code=status.HTTP_204_NO_CONTENT)
async def disable(body: PasswordAndCode, session: Session) -> Response:
    _require_person(session)
    await _checked(session, body)
    async with tenant_tx(session.principal) as conn:
        try:
            await two_factor.disable(conn)
        except psycopg.errors.RestrictViolation as exc:
            # An organization the person belongs to requires it.
            raise HTTPException(409, str(exc).splitlines()[0].rstrip(".") + ".") from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------------------
# Setting it up during a sign-in, because the organization requires it
# ---------------------------------------------------------------------------


async def _pending(request: Request) -> two_factor.Challenge:
    """The pending sign-in this browser holds, or a refusal."""
    token = request.cookies.get(two_factor.CHALLENGE_COOKIE)
    if not token:
        raise _refusal(two_factor.ChallengeInvalid("Enter your password again."))
    async with unscoped_tx() as conn:
        try:
            return await two_factor.open_challenge(conn, token)
        except two_factor.ChallengeInvalid as exc:
            raise _refusal(exc) from None


@router.post("/login/two-factor/setup", response_model=SetupStarted)
async def start_required_setup(request: Request) -> SetupStarted:
    """A secret for someone whose organization requires a second factor.

    No password is asked for again: the pending sign-in cookie exists only
    because the right password was entered in this browser a moment ago.
    """
    challenge = await _pending(request)
    reason = two_factor.not_configured_reason()
    if reason is not None:
        raise _refusal(two_factor.TwoFactorUnavailable(reason))
    async with unscoped_tx() as conn:
        if not await two_factor.organization_requires(conn, challenge.org_id):
            raise HTTPException(
                status.HTTP_409_CONFLICT, "Set up two-factor sign-in from your account instead."
            )
        account = await (
            await conn.execute("select email from app_user where id = %s", (challenge.user_id,))
        ).fetchone()
        try:
            secret = await two_factor.begin_setup(conn, challenge.user_id)
        except (two_factor.AlreadyEnabled, two_factor.TwoFactorUnavailable) as exc:
            raise _refusal(exc) from None
    uri = two_factor.provisioning_uri(secret, account["email"] if account else "account")
    return SetupStarted(secret=secret, otpauth_uri=uri, qr_code=two_factor.qr_code(uri))


class EnrolledIdentity(Identity):
    # Shown once, as they are when two-factor is turned on from the account page.
    recovery_codes: list[str]


@router.post("/login/two-factor/enrol", response_model=EnrolledIdentity)
async def finish_required_setup(
    body: CodeBody, request: Request, response: Response
) -> EnrolledIdentity:
    """Confirm the first code, turn two-factor on, and finish the sign-in."""
    challenge = await _pending(request)
    failure: Exception | None = None
    identity: Identity | None = None
    codes: list[str] = []
    # One transaction: the code is checked, the second factor recorded and the
    # session issued together, or none of it happens.
    async with unscoped_tx() as conn:
        try:
            codes = await two_factor.enrol_for_challenge(conn, challenge, body.code)
            await two_factor.complete_challenge(conn, challenge)
            identity = await open_session(
                conn, challenge.user_id, challenge.org_id, request, response
            )
        except _FAILURES as exc:
            failure = exc
    if failure is not None:
        raise _refusal(failure)
    assert identity is not None
    response.delete_cookie(**two_factor_cookie(None))  # type: ignore[arg-type]
    return EnrolledIdentity(**identity.model_dump(), recovery_codes=codes)


# ---------------------------------------------------------------------------
# The organization's rule
# ---------------------------------------------------------------------------


class Adoption(BaseModel):
    """Who is covered, for owners and administrators. No secrets, only counts."""

    members: int
    password_members: int
    with_two_factor: int
    without_two_factor: int
    required: bool


class Requirement(BaseModel):
    required: bool


@router.get("/two-factor/organization", response_model=Adoption)
async def organization_two_factor(session: Session) -> Adoption:
    _require_person(session)
    async with tenant_tx(session.principal) as conn:
        try:
            row = await (await conn.execute("select * from two_factor_adoption()")).fetchone()
        except psycopg.errors.InsufficientPrivilege:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Only owners and administrators can see this.",
            ) from None
    assert row is not None
    return Adoption(**row)


@router.put("/two-factor/organization", response_model=Adoption)
async def require_two_factor(body: Requirement, session: Session) -> Adoption:
    """Require two-factor sign-in on password accounts, or stop requiring it.

    Someone without their own second factor cannot turn this on: they would be
    the first person it stopped, in a browser they may not be able to repeat.
    Single sign-on is unaffected, as it is throughout.
    """
    _require_person(session)
    async with tenant_tx(session.principal) as conn:
        try:
            await conn.execute("select set_two_factor_requirement(%s)", (body.required,))
        except psycopg.errors.InsufficientPrivilege:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Only owners and administrators can change this.",
            ) from None
        except psycopg.errors.RestrictViolation as exc:
            raise HTTPException(409, str(exc).splitlines()[0].rstrip(".") + ".") from None
    return await organization_two_factor(session)
