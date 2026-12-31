"""Settings → Access: the IP allowlist, trusted email domains and sign-in alerts (0126)."""

from __future__ import annotations

import datetime as dt
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from ats.api.deps import Caller, Tx, require_role
from ats.core import access_rules
from ats.core.auth import SessionContext

router = APIRouter(prefix="/settings/access", tags=["access"])
Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]


class AccessSettings(BaseModel):
    ip_allowlist: list[str] = Field(default_factory=list, max_length=100)
    trusted_domains: list[str] = Field(default_factory=list, max_length=50)
    sign_in_alerts: bool = True

    @field_validator("ip_allowlist")
    @classmethod
    def _networks(cls, value: list[str]) -> list[str]:
        out = []
        for item in value:
            if not item.strip():
                continue
            try:
                out.append(str(access_rules.parse_network(item)))
            except ValueError:
                raise ValueError(f"{item.strip()!r} is not an address or range, such as"
                                 " 203.0.113.7 or 203.0.113.0/24.") from None
        return out

    @field_validator("trusted_domains")
    @classmethod
    def _domains(cls, value: list[str]) -> list[str]:
        out = []
        for item in value:
            domain = item.strip().lower().lstrip("@")
            if not domain:
                continue
            if "." not in domain or " " in domain or "/" in domain:
                raise ValueError(f"{item.strip()!r} is not a domain, such as example.com.")
            out.append(domain)
        return out


class AccessView(AccessSettings):
    your_address: str | None
    updated_at: dt.datetime | None = None


@router.get("", response_model=AccessView)
async def access_settings(request: Request, conn: Tx, caller: Caller, admin: Admin) -> AccessView:
    row = await (await conn.execute("select * from security_setting")).fetchone()
    you = request.client.host if request.client else None
    if row is None:
        return AccessView(your_address=you)
    return AccessView(
        ip_allowlist=[str(n) for n in row["ip_allowlist"]],
        trusted_domains=list(row["trusted_domains"]),
        sign_in_alerts=row["sign_in_alerts"],
        your_address=you,
        updated_at=row["updated_at"],
    )


@router.put("", response_model=AccessView)
async def save_access(
    body: AccessSettings, request: Request, conn: Tx, caller: Caller, admin: Admin
) -> AccessView:
    you = request.client.host if request.client else None
    networks = tuple(access_rules.parse_network(n) for n in body.ip_allowlist)
    if networks and not access_rules.ip_allowed(you, networks):
        raise HTTPException(
            422, f"That list would shut you out: you are at {you}. Add it, or a range that"
            " includes it, before saving.",
        )
    await conn.execute(
        "insert into security_setting (org_id, ip_allowlist, trusted_domains, sign_in_alerts,"
        " updated_by) values (%s, %s::cidr[], %s, %s, %s) on conflict (org_id) do update set"
        " ip_allowlist = excluded.ip_allowlist, trusted_domains = excluded.trusted_domains,"
        " sign_in_alerts = excluded.sign_in_alerts, updated_by = excluded.updated_by",
        (caller.org_id, body.ip_allowlist, body.trusted_domains, body.sign_in_alerts,
         caller.user_id),
    )
    access_rules.forget(caller.org_id)
    return await access_settings(request, conn, caller, admin)
