"""E-signature through DocuSeal (migration 0123): the set-up, and the candidate's way in.

Administrators save a DocuSeal API key under Integrations → E-signature. The
candidate's offer page then offers "Sign with DocuSeal", which sends the
letter to DocuSeal and returns the candidate's signing page.
"""

from __future__ import annotations

import datetime as dt
from typing import Annotated, Literal

import httpx
import psycopg
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, field_validator

from ats.api.deps import Caller, Tx, require_role
from ats.api.routers.offer_signing import TokenBody
from ats.api.routers.offer_signing import _refusal as letter_refusal
from ats.core import docuseal
from ats.core.auth import SessionContext, token_hash
from ats.db import unscoped_tx

router = APIRouter(tags=["e-signature"])
Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]


class EsignSetup(BaseModel):
    provider: Literal["docuseal"] | None
    base_url: str
    status: Literal["ok", "error"] = "ok"
    last_error: str | None = None
    updated_at: dt.datetime | None = None


class EsignSettings(BaseModel):
    base_url: str = Field(default="https://api.docuseal.com", max_length=200)
    # Left out to keep the saved key.
    api_key: str | None = Field(default=None, max_length=500)

    @field_validator("base_url")
    @classmethod
    def _https(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if not value.startswith("https://") or any(c in value for c in " ?#"):
            raise ValueError(
                "Use DocuSeal's https:// API address: https://api.docuseal.com,"
                " https://api.docuseal.eu, or https://your-docuseal-server/api"
            )
        return value


@router.get("/integrations/esign", response_model=EsignSetup)
async def esign_setup(conn: Tx, caller: Caller, admin: Admin) -> EsignSetup:
    row = await (await conn.execute("select * from esign_setting")).fetchone()
    if row is None:
        return EsignSetup(provider=None, base_url="https://api.docuseal.com")
    return EsignSetup(
        provider="docuseal",
        base_url=row["base_url"],
        status=row["status"],
        last_error=row["last_error"],
        updated_at=row["updated_at"],
    )


@router.put("/integrations/esign", response_model=EsignSetup)
async def save_esign(body: EsignSettings, conn: Tx, caller: Caller, admin: Admin) -> EsignSetup:
    """Save DocuSeal. A new key, or a new address, is checked with DocuSeal first."""
    saved = await (await conn.execute("select * from esign_setting for update")).fetchone()
    key = body.api_key.strip() if body.api_key else None
    if key is None and saved is None:
        raise HTTPException(422, "Enter your DocuSeal API key.")
    if key or (saved and saved["base_url"] != body.base_url):
        try:
            await docuseal.check_key(
                body.base_url,
                key or docuseal.unseal(saved["api_key_sealed"]),  # type: ignore[index]
            )
        except docuseal.DocusealError as exc:
            raise HTTPException(422, str(exc)) from None
        except httpx.TransportError:
            raise HTTPException(502, f"Could not reach DocuSeal at {body.base_url}.") from None
    sealed = docuseal.seal(key) if key else saved["api_key_sealed"]  # type: ignore[index]
    await conn.execute(
        "insert into esign_setting (org_id, base_url, api_key_sealed, updated_by)"
        " values (%s, %s, %s, %s) on conflict (org_id) do update set base_url = excluded.base_url,"
        " api_key_sealed = excluded.api_key_sealed, updated_by = excluded.updated_by,"
        " status = 'ok', last_error = null",
        (caller.org_id, body.base_url, sealed, caller.user_id),
    )
    return await esign_setup(conn, caller, admin)


@router.delete("/integrations/esign", status_code=204)
async def remove_esign(conn: Tx, caller: Caller, admin: Admin) -> Response:
    """Back to openATS's own typed-name signature. Letters already signed stay signed."""
    await conn.execute("delete from esign_setting")
    return Response(status_code=204)


class EsignStart(BaseModel):
    url: str


@router.post("/offer-signing/esign", response_model=EsignStart)
async def start_esign(body: TokenBody) -> EsignStart:
    """The candidate chose to sign with DocuSeal: their signing page, made once."""
    hashed = token_hash(body.token)
    try:
        async with unscoped_tx() as conn:
            row = await (
                await conn.execute("select * from offer_esign_for_token(%s)", (hashed,))
            ).fetchone()
    except psycopg.Error as exc:
        raise letter_refusal(exc) from None
    if row is None:
        raise HTTPException(404, "This offer is not signed through DocuSeal.")
    if row["sign_url"] and row["esign_status"] == "pending":
        return EsignStart(url=row["sign_url"])
    if not row["candidate_email"]:
        raise HTTPException(409, "There is no email address to sign with. Contact the hiring team.")
    pdf = docuseal.letter_for_signing(
        organization=row["organization_name"],
        job_title=row["job_title"],
        body=row["body"],
        letter_id=str(row["letter_id"]),
    )
    try:
        submission, url = await docuseal.create_submission(
            row["base_url"],
            docuseal.unseal(row["api_key_sealed"]),
            pdf,
            name=f"Offer letter · {row['job_title']}",
            email=row["candidate_email"],
            signer_name=row["candidate_name"],
        )
    except (docuseal.DocusealError, httpx.TransportError) as exc:
        raise HTTPException(
            502,
            f"Signing with DocuSeal is not available right now ({exc}). Try again shortly,"
            " or contact the hiring team.",
        ) from None
    try:
        async with unscoped_tx() as conn:
            await conn.execute("select record_offer_esign(%s, %s, %s)", (hashed, submission, url))
    except psycopg.Error as exc:
        raise letter_refusal(exc) from None
    return EsignStart(url=url)
