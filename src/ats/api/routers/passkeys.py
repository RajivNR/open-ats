"""Passkeys: add, rename and remove them under your account, and sign in with one.

Adding a passkey needs the account's password again, as two-factor setup does,
so a session left open on a shared computer cannot quietly add someone else's
device. Signing in with a passkey counts as two factors (migration 0119).
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

import psycopg
from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from ats.api.deps import Session
from ats.api.routers.auth import (
    Identity,
    authenticate_committed,
    choose_membership,
    open_session,
)
from ats.core import auth, passkeys
from ats.core.auth import SessionContext
from ats.db import tenant_tx, unscoped_tx

router = APIRouter(prefix="/auth", tags=["auth"])


def _require_person(session: SessionContext) -> None:
    if session.api_key_id is not None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "API keys cannot manage passkeys.")


def _rp(request: Request) -> passkeys.RelyingParty:
    return passkeys.relying_party(str(request.base_url))


class PasskeyRow(BaseModel):
    id: uuid.UUID
    name: str
    backed_up: bool
    created_at: dt.datetime
    last_used_at: dt.datetime | None


class Ceremony(BaseModel):
    """A challenge to answer, and the options to hand the browser's WebAuthn call."""

    challenge_id: uuid.UUID
    options: dict[str, Any]


class PasswordBody(BaseModel):
    password: str = Field(min_length=1, max_length=1024)


class NewPasskey(BaseModel):
    challenge_id: uuid.UUID
    name: str = Field(min_length=1, max_length=60)
    # The PublicKeyCredential as JSON, as the browser's toJSON() gives it.
    credential: dict[str, Any]


class PasskeyName(BaseModel):
    name: str = Field(min_length=1, max_length=60)


class PasskeySignIn(BaseModel):
    challenge_id: uuid.UUID
    credential: dict[str, Any]
    org_slug: str | None = None


def _refused(exc: passkeys.PasskeyRefused) -> HTTPException:
    return HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


@router.get("/passkeys", response_model=list[PasskeyRow])
async def list_passkeys(session: Session) -> list[PasskeyRow]:
    _require_person(session)
    async with unscoped_tx() as conn:
        rows = await passkeys.list_for(conn, session.principal.user_id)
    return [PasskeyRow(**row) for row in rows]


@router.post("/passkeys/options", response_model=Ceremony)
async def passkey_options(body: PasswordBody, request: Request, session: Session) -> Ceremony:
    """Start adding a passkey. The password is asked again first."""
    _require_person(session)
    await authenticate_committed(session.email, body.password)
    async with unscoped_tx() as conn:
        challenge_id, options = await passkeys.registration_options(
            conn, session.principal.user_id, session.email, session.full_name, _rp(request)
        )
    return Ceremony(challenge_id=challenge_id, options=options)


@router.post("/passkeys", response_model=PasskeyRow, status_code=201)
async def add_passkey(body: NewPasskey, request: Request, session: Session) -> PasskeyRow:
    _require_person(session)
    async with tenant_tx(session.principal) as conn:
        try:
            passkey_id = await passkeys.finish_registration(
                conn, session.principal.user_id, body.challenge_id, body.credential,
                body.name, _rp(request),
            )
        except passkeys.PasskeyRefused as exc:
            raise _refused(exc) from None
        except psycopg.errors.UniqueViolation:
            raise HTTPException(409, "That passkey is already on an account.") from None
        except psycopg.errors.CheckViolation as exc:
            raise HTTPException(422, str(exc).splitlines()[0]) from None
        rows = await passkeys.list_for(conn, session.principal.user_id)
    return PasskeyRow(**next(row for row in rows if row["id"] == passkey_id))


@router.patch("/passkeys/{passkey_id}", response_model=PasskeyRow)
async def rename_passkey(passkey_id: uuid.UUID, body: PasskeyName, session: Session) -> PasskeyRow:
    _require_person(session)
    async with tenant_tx(session.principal) as conn:
        try:
            await conn.execute("select rename_passkey(%s, %s)", (passkey_id, body.name))
        except psycopg.errors.NoDataFound:
            raise HTTPException(404, "No such passkey.") from None
        rows = await passkeys.list_for(conn, session.principal.user_id)
    return PasskeyRow(**next(row for row in rows if row["id"] == passkey_id))


@router.delete("/passkeys/{passkey_id}", status_code=204)
async def remove_passkey(passkey_id: uuid.UUID, session: Session) -> Response:
    _require_person(session)
    async with tenant_tx(session.principal) as conn:
        try:
            await conn.execute("select remove_passkey(%s)", (passkey_id,))
        except psycopg.errors.NoDataFound:
            raise HTTPException(404, "No such passkey.") from None
    return Response(status_code=204)


@router.post("/login/passkey/options", response_model=Ceremony)
async def sign_in_options(request: Request) -> Ceremony:
    """A challenge for any passkey made for this site. The device picks the account."""
    async with unscoped_tx() as conn:
        challenge_id, options = await passkeys.sign_in_options(conn, _rp(request))
    return Ceremony(challenge_id=challenge_id, options=options)


@router.post(
    "/login/passkey",
    response_model=Identity,
    responses={409: {"description": "`org_required`: the account has several organizations"}},
)
async def sign_in(body: PasskeySignIn, request: Request, response: Response) -> Identity:
    """Sign in with a passkey. It counts as two factors, so no code is asked for."""
    failure: passkeys.PasskeyRefused | None = None
    user_id: uuid.UUID | None = None
    # The used challenge and the new sign count are kept even when the sign-in
    # goes no further, so neither can be tried again.
    async with unscoped_tx() as conn:
        try:
            user_id = await passkeys.finish_sign_in(
                conn, body.challenge_id, body.credential, _rp(request)
            )
        except passkeys.PasskeyRefused as exc:
            failure = exc
    if failure is not None or user_id is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(failure))
    async with unscoped_tx() as conn:
        chosen = choose_membership(await auth.memberships(conn, user_id), body.org_slug)
        return await open_session(conn, user_id, chosen["org_id"], request, response)
