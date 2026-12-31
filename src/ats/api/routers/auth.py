"""Sign in, sign out, and who am I.

These endpoints deliberately give away as little as possible on failure. A login
form that answers differently for an unknown email and a wrong password is a
list of your users waiting to be enumerated.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ats.api.deps import SESSION_COOKIE, Session, cookie_kwargs, session_token
from ats.core import access_rules, auth, two_factor
from ats.db import Conn, unscoped_tx

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    # Deliberately a plain string, not EmailStr. Validating the address shape
    # here would answer "that is not a valid email" with a 422 while a real
    # address answers 401, which tells an attacker which addresses are worth
    # trying. Login takes what it is given and lets authentication decide.
    # Shape validation belongs on account creation, where it helps the user.
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=1024)
    # Which organization to act in. Omitted means the only one, and is an error
    # if the user belongs to several.
    org_slug: str | None = None


class Membership(BaseModel):
    org_id: uuid.UUID
    org_name: str
    org_slug: str
    role: str


class Identity(BaseModel):
    user_id: uuid.UUID
    email: str
    full_name: str
    org_id: uuid.UUID
    role: str
    can_view_eeo: bool
    expires_at: dt.datetime


async def authenticate_committed(email: str, password: str) -> uuid.UUID:
    """Commit failed attempts before translating a failure into an HTTP error."""
    failure: Exception | None = None
    user_id: uuid.UUID | None = None
    async with unscoped_tx() as conn:
        try:
            user_id = await auth.authenticate(conn, email.strip().lower(), password)
        except (auth.AccountLocked, auth.AuthenticationFailed) as exc:
            failure = exc
    if isinstance(failure, auth.AccountLocked):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, str(failure))
    if failure is not None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Those credentials are not valid.")
    assert user_id is not None
    return user_id


def sign_in_alert(ip: str | None, agent: str | None) -> tuple[str, str]:
    """The email someone gets about a sign-in from somewhere new."""
    when = dt.datetime.now(dt.UTC).strftime("%d %B %Y, %H:%M UTC").lstrip("0")
    body = "\n".join([
        "Someone signed in to your openATS account from a device or network not used in the last"
        " 90 days.",
        "",
        f"When: {when}",
        f"Network: {ip or 'unknown'}",
        f"Browser: {(agent or 'unknown')[:120]}",
        "",
        "If this was you, there is nothing to do. If not, change your password now, and sign"
        " out other sessions from Account → Sign-in and security.",
    ])
    return "A new sign-in to your openATS account", body


def choose_membership(available: list[Any], org_slug: str | None) -> Any:
    """The organization to sign in to: the one named, or the only one there is."""
    if not available:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "That account is not an active member of any organization.",
        )
    if org_slug:
        chosen = next((m for m in available if m["org_slug"] == org_slug), None)
        if chosen is None:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "No access to that organization.")
        return chosen
    if len(available) == 1:
        return available[0]
    raise HTTPException(
        status.HTTP_409_CONFLICT,
        detail={
            "code": "org_required",
            "message": "This account belongs to several organizations. Name one.",
            "organizations": [{"slug": m["org_slug"], "name": m["org_name"]} for m in available],
        },
    )


async def open_session(
    conn: Conn, user_id: uuid.UUID, org_id: uuid.UUID, request: Request, response: Response
) -> Identity:
    """Issue a session, set its cookie, and describe who is now signed in."""
    ip = request.client.host if request.client else None
    agent = request.headers.get("user-agent")
    rules = await access_rules.rules_for(org_id, conn)
    if not access_rules.ip_allowed(ip, rules.networks):
        raise HTTPException(status.HTTP_403_FORBIDDEN, access_rules.refusal(ip))
    token, expires = await auth.issue_session(
        conn,
        user_id,
        org_id,
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )
    context = await auth.resolve_session(conn, token)
    await conn.execute(
        "select note_sign_in(%s, %s, %s, %s, %s)",
        (user_id, org_id, access_rules.fingerprint(ip, agent), *sign_in_alert(ip, agent)),
    )
    max_age = int((expires - dt.datetime.now(dt.UTC)).total_seconds())
    response.set_cookie(value=token, **cookie_kwargs(max_age))  # type: ignore[arg-type]
    return Identity(
        user_id=context.principal.user_id,
        email=context.email,
        full_name=context.full_name,
        org_id=context.principal.org_id,
        role=context.role,
        can_view_eeo=context.can_view_eeo,
        expires_at=context.expires_at,
    )


@router.post(
    "/login",
    response_model=Identity,
    responses={
        401: {"description": "Wrong credentials, or `two_factor_required` with a pending sign-in"}
    },
)
async def login(
    body: LoginRequest, request: Request, response: Response
) -> Identity | JSONResponse:
    """Check a password. With two-factor sign-in on, no session is issued yet.

    Instead the answer is 401 with the code `two_factor_required`, and a
    short-lived cookie that lets this browser, and only it, finish the sign-in
    at `/auth/login/two-factor`. The cookie is useless without the code.

    Someone with no second factor signing in to an organization that requires
    one gets the same cookie with the code `two_factor_setup_required`, and
    sets one up at `/auth/login/two-factor/setup` before any session exists.
    """
    user_id = await authenticate_committed(body.email, body.password)
    async with unscoped_tx() as conn:
        available = await auth.memberships(conn, user_id)
        if not available:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "That account is not an active member of any organization.",
            )

        chosen = choose_membership(available, body.org_slug)

        has_second_factor = await two_factor.enabled(conn, user_id)
        if not has_second_factor and not await two_factor.organization_requires(
            conn, chosen["org_id"]
        ):
            return await open_session(conn, user_id, chosen["org_id"], request, response)
        challenge = await two_factor.start_challenge(conn, user_id, chosen["org_id"])

    pending = JSONResponse(
        status_code=status.HTTP_401_UNAUTHORIZED,
        content={
            "detail": (
                {
                    "code": "two_factor_required",
                    "message": "Enter the code from your authenticator app.",
                }
                if has_second_factor
                else {
                    "code": "two_factor_setup_required",
                    "message": f"{chosen['org_name']} requires two-factor sign-in. "
                    "Set it up to finish signing in.",
                }
            )
        },
    )
    pending.set_cookie(**two_factor_cookie(challenge))  # type: ignore[arg-type]
    return pending


def two_factor_cookie(value: str | None) -> dict[str, object]:
    """The pending sign-in cookie, sent only to the sign-in routes."""
    base = {**cookie_kwargs(), "key": two_factor.CHALLENGE_COOKIE, "path": "/api/auth/login"}
    if value is None:
        return {"key": base["key"], "path": base["path"]}
    return {**base, "value": value, "max_age": int(two_factor.CHALLENGE_TTL.total_seconds())}


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(request: Request, response: Response) -> Response:
    token = session_token(request)
    if token:
        async with unscoped_tx() as conn:
            await auth.revoke_session(conn, token)
    # Clear the cookie whether or not the token was valid, so a stale one does
    # not linger and produce confusing 401s on every later request.
    response.delete_cookie(key=cookie_kwargs()["key"], path="/")  # type: ignore[arg-type]
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.get("/me", response_model=Identity)
async def me(session: Session) -> Identity:
    return Identity(
        user_id=session.principal.user_id,
        email=session.email,
        full_name=session.full_name,
        org_id=session.principal.org_id,
        role=session.role,
        can_view_eeo=session.can_view_eeo,
        expires_at=session.expires_at,
    )


@router.get("/organizations", response_model=list[Membership])
async def organizations(session: Session) -> list[Membership]:
    async with unscoped_tx() as conn:
        rows = await auth.memberships(conn, session.principal.user_id)
    return [Membership(**row) for row in rows]


class SwitchRequest(BaseModel):
    org_id: uuid.UUID


@router.post("/switch", response_model=Identity)
async def switch(body: SwitchRequest, request: Request, session: Session) -> Identity:
    """Move an existing session to another organization the user belongs to.

    The same session, repointed. Issuing a second one would leave the first
    alive and give the user two tenancies at once.
    """
    token = session_token(request)
    assert token is not None  # current_session would have rejected otherwise
    async with unscoped_tx() as conn:
        # A session issued without a second factor cannot be carried into an
        # organization that requires one; the second factor is set up first.
        if await two_factor.organization_requires(
            conn, body.org_id
        ) and not await two_factor.enabled(conn, session.principal.user_id):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "That organization requires two-factor sign-in. Turn it on in your account first.",
            )
        try:
            await auth.switch_organization(conn, token, body.org_id)
        except auth.SessionInvalid as exc:
            raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from None
        context = await auth.resolve_session(conn, token)

    return Identity(
        user_id=context.principal.user_id,
        email=context.email,
        full_name=context.full_name,
        org_id=context.principal.org_id,
        role=context.role,
        can_view_eeo=context.can_view_eeo,
        expires_at=context.expires_at,
    )


class PasswordChange(BaseModel):
    current_password: str
    new_password: str = Field(min_length=auth.MIN_PASSWORD_LENGTH, max_length=1024)


@router.post("/password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(body: PasswordChange, session: Session) -> Response:
    """Change a password and sign out all sessions, including this one."""
    await authenticate_committed(session.email, body.current_password)
    async with unscoped_tx() as conn:
        try:
            await auth.set_password(conn, session.principal.user_id, body.new_password)
        except auth.WeakPassword as exc:
            raise HTTPException(422, str(exc)) from None
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.delete_cookie(key=SESSION_COOKIE, path="/")
    return response
