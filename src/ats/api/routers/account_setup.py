"""Single-use invitations and email-based account recovery."""

from __future__ import annotations

import secrets

import psycopg
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ats.api.deps import session_token
from ats.core import auth
from ats.core.email_config import SmtpConfig, sending_config, site_address
from ats.core.messaging import get_email_sender
from ats.db import Conn, unscoped_tx

router = APIRouter(prefix="/auth", tags=["account-setup"])


class SecretToken(BaseModel):
    token: str = Field(min_length=32, max_length=200)


@router.post("/invitation")
async def invitation_details(body: SecretToken) -> dict[str, str | bool]:
    async with unscoped_tx() as conn:
        row = await (
            await conn.execute("select * from invitation_info(%s)", (auth.token_hash(body.token),))
        ).fetchone()
    if not row:
        raise HTTPException(404, "Invitation expired or unavailable.")
    return {
        "organization": row["org_name"],
        "email": row["email"],
        "role": row["role"],
        "existing_account": row["existing_user_id"] is not None,
    }


class AcceptInvitation(SecretToken):
    full_name: str = Field(min_length=1, max_length=200)
    password: str | None = Field(default=None, min_length=12, max_length=1024)


@router.post("/accept-invitation")
async def accept_invitation(body: AcceptInvitation, request: Request) -> dict[str, str]:
    async with unscoped_tx() as conn:
        invitation = await (
            await conn.execute("select * from invitation_info(%s)", (auth.token_hash(body.token),))
        ).fetchone()
        if not invitation:
            raise HTTPException(404, "Invitation expired or unavailable.")
        existing = None
        if invitation["existing_user_id"]:
            token = session_token(request)
            if not token:
                raise HTTPException(401, "Sign in to your existing account before accepting.")
            try:
                session = await auth.resolve_session(conn, token)
            except auth.SessionInvalid:
                raise HTTPException(
                    401, "Sign in to your existing account before accepting."
                ) from None
            if session.principal.user_id != invitation["existing_user_id"]:
                raise HTTPException(403, "Sign in with the invited email address.")
            existing = session.principal.user_id
        elif not body.password:
            raise HTTPException(422, "Choose a password with at least 12 characters.")
        try:
            await conn.execute(
                "select accept_invitation(%s,%s,%s,%s)",
                (
                    auth.token_hash(body.token),
                    existing,
                    body.full_name,
                    auth.hash_password(body.password) if body.password and not existing else None,
                ),
            )
        except psycopg.errors.RestrictViolation:
            raise HTTPException(409, "This invitation is no longer available.") from None
    return {"status": "accepted"}


class RecoveryRequest(BaseModel):
    email: str = Field(min_length=1, max_length=320)


@router.post("/forgot-password", status_code=202)
async def forgot_password(body: RecoveryRequest, request: Request) -> dict[str, str]:
    answer = {"status": "If this account supports password recovery, instructions will be emailed."}
    allowed = True
    account: SmtpConfig | None = None
    token = secrets.token_urlsafe(32)
    email = body.email.strip().lower()
    async with unscoped_tx() as conn:
        # Both successful and unsuccessful attempts consume quota and commit.
        for key in (
            "email:" + email,
            "ip:" + (request.client.host if request.client else "unknown"),
        ):
            row = await (
                await conn.execute(
                    "insert into recovery_throttle(key) values(%s) on conflict(key) do update set"
                    " attempts=case when recovery_throttle.window_start<now()-interval '1 hour'"
                    " then 1 else recovery_throttle.attempts+1 end,"
                    " window_start=case when recovery_throttle.window_start<now()-interval '1 hour'"
                    " then now() else recovery_throttle.window_start end returning attempts",
                    (auth.token_hash(key),),
                )
            ).fetchone()
            if row and row["attempts"] > (5 if key.startswith("email:") else 30):
                allowed = False
        if allowed:
            user = await (await conn.execute("select recovery_user(%s) as id", (email,))).fetchone()
            user_id = user["id"] if user else None
            account = await _recovery_account(conn, user_id) if user_id else None
            if account:
                await conn.execute(
                    "insert into password_recovery(user_id,token_hash) values(%s,%s)",
                    (user_id, auth.token_hash(token)),
                )
    if account:
        try:
            await get_email_sender(account).send(
                to=[email],
                subject="Reset your openATS password",
                body_text="Reset your password using this link within 30 minutes:\n"
                + site_address()
                + "/reset-password#"
                + token,
                from_address=account.from_address,
            )
        except (OSError, ValueError):
            pass  # Do not reveal account existence or mail-server errors.
    return answer


async def _recovery_account(conn: Conn, user_id: object) -> SmtpConfig | None:
    """The account a reset email goes through, when one can go at all.

    Nobody is signed in, so no organization is in context: the person's
    earliest organization with email set up sends it, else the server's own
    account. With neither, or no site address for the link, nothing is sent.
    """
    row = await (
        await conn.execute("select recovery_mail_org(%s) as org_id", (user_id,))
    ).fetchone()
    config, problem = await sending_config(conn, row["org_id"] if row else None)
    return None if problem else config


class ResetPassword(SecretToken):
    password: str = Field(min_length=12, max_length=1024)


@router.post("/reset-password")
async def reset_password(body: ResetPassword) -> dict[str, str]:
    async with unscoped_tx() as conn:
        row = await (
            await conn.execute(
                "select user_id from password_recovery where token_hash=%s"
                " and expires_at>now() and consumed_at is null for update",
                (auth.token_hash(body.token),),
            )
        ).fetchone()
        if not row:
            raise HTTPException(400, "This recovery link has expired or was already used.")
        await auth.set_password(conn, row["user_id"], body.password)
        await conn.execute(
            "update password_recovery set consumed_at=now()"
            " where user_id=%s and consumed_at is null",
            (row["user_id"],),
        )
    return {"status": "Password reset. Sign in with your new password."}
