"""Settings → Single sign-on: identity providers and the email domains they sign in.

Owners and administrators only (and the database agrees: see 0060). Three
rules shape this module:

- Secrets are write-only. A client secret is never returned; the screen shows
  only whether one is saved. Naming an environment variable instead keeps the
  secret out of the database, and is offered first.
- A domain signs people in only once it is verified, by a DNS TXT record the
  organization adds. Otherwise anyone could claim someone else's domain.
- A provider is switched on only when it has a verified domain, and creating
  accounts on first sign-in never grants owner or administrator.
"""

from __future__ import annotations

import datetime as dt
import secrets
import uuid
from typing import Annotated, Any, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from ats.api.deps import Caller, Tx, require_role
from ats.core.auth import SessionContext
from ats.core.email_config import site_address

Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]
router = APIRouter(prefix="/settings/sso", tags=["single sign-on"])

# First sign-in may create a person, but never with the keys to the workspace.
ProvisionedRole = Literal["recruiter", "hiring_manager", "interviewer", "limited"]
VERIFY_PREFIX = "_ats-verification"


class SsoDomainView(BaseModel):
    id: uuid.UUID
    domain: str
    verified_at: dt.datetime | None
    # The TXT record to add: its name, and the exact value.
    record_name: str
    record_value: str


class SsoProviderView(BaseModel):
    id: uuid.UUID
    name: str
    protocol: Literal["oidc", "saml"]
    is_active: bool
    issuer: str | None
    client_id: str | None
    secret_saved: bool
    client_secret_env: str | None
    scopes: str
    entity_id: str | None
    sso_url: str | None
    certificate_saved: bool
    claim_email: str
    claim_name: str
    jit_provisioning: bool
    default_role: str
    domains: list[SsoDomainView]
    # What to give the identity provider when registering this app.
    saml_metadata_url: str | None


class SsoSettings(BaseModel):
    providers: list[SsoProviderView]
    oidc_redirect_uri: str
    saml_acs_url: str


class SsoProviderInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    protocol: Literal["oidc", "saml"] = "oidc"
    issuer: str | None = Field(default=None, max_length=500, pattern=r"^https://\S+$")
    client_id: str | None = Field(default=None, max_length=300)
    # Write-only. Leave out to keep what is saved.
    client_secret: str | None = Field(default=None, max_length=2000)
    client_secret_env: str | None = Field(
        default=None, max_length=100, pattern=r"^[A-Z_][A-Z0-9_]*$"
    )
    scopes: str = Field(default="openid email profile", max_length=300)
    entity_id: str | None = Field(default=None, max_length=500)
    sso_url: str | None = Field(default=None, max_length=500, pattern=r"^https://\S+$")
    # Write-only in effect: leave out to keep the saved certificate.
    x509_cert: str | None = Field(default=None, max_length=20000)
    claim_email: str = Field(default="email", min_length=1, max_length=100)
    claim_name: str = Field(default="name", min_length=1, max_length=100)
    jit_provisioning: bool = False
    default_role: ProvisionedRole = "interviewer"


class SsoDomainInput(BaseModel):
    domain: str = Field(min_length=3, max_length=253)


def _base(request: Request) -> str:
    base = site_address()
    return base.rstrip("/") if base else str(request.base_url).rstrip("/")


def _record(domain: str, token: str | None) -> tuple[str, str]:
    return f"{VERIFY_PREFIX}.{domain}", f"ats-verification={token or ''}"


async def _load(conn: Tx, request: Request) -> SsoSettings:
    providers = await (
        await conn.execute("select * from identity_provider order by created_at")
    ).fetchall()
    domains = await (
        await conn.execute("select * from sso_domain order by domain")
    ).fetchall()
    base = _base(request)
    views = []
    for row in providers:
        views.append(
            SsoProviderView(
                id=row["id"],
                name=row["name"],
                protocol=row["protocol"],
                is_active=row["is_active"],
                issuer=row["issuer"],
                client_id=row["client_id"],
                secret_saved=bool(row["client_secret"]),
                client_secret_env=row["client_secret_env"],
                scopes=row["scopes"],
                entity_id=row["entity_id"],
                sso_url=row["sso_url"],
                certificate_saved=bool(row["x509_cert"]),
                claim_email=row["claim_email"],
                claim_name=row["claim_name"],
                jit_provisioning=row["jit_provisioning"],
                default_role=row["default_role"],
                domains=[
                    SsoDomainView(
                        id=d["id"],
                        domain=str(d["domain"]),
                        verified_at=d["verified_at"],
                        record_name=_record(str(d["domain"]), d["verification_token"])[0],
                        record_value=_record(str(d["domain"]), d["verification_token"])[1],
                    )
                    for d in domains
                    if d["identity_provider_id"] == row["id"]
                ],
                saml_metadata_url=f"{base}/api/auth/sso/saml/{row['id']}/metadata"
                if row["protocol"] == "saml"
                else None,
            )
        )
    return SsoSettings(
        providers=views,
        oidc_redirect_uri=f"{base}/api/auth/sso/callback",
        saml_acs_url=f"{base}/api/auth/sso/saml/callback",
    )


def _columns(body: SsoProviderInput, existing: dict[str, Any] | None) -> dict[str, Any]:
    """The columns to store, keeping saved secrets unless new ones are given."""
    values: dict[str, Any] = body.model_dump(
        exclude={"client_secret", "client_secret_env", "x509_cert"}
    )
    if body.protocol == "oidc":
        if not body.issuer or not body.client_id:
            raise HTTPException(422, "An OpenID Connect provider needs its issuer and client ID.")
        if body.client_secret and body.client_secret_env:
            raise HTTPException(
                422, "Give the secret, or the environment variable that holds it, not both."
            )
        if body.client_secret:
            values["client_secret"], values["client_secret_env"] = body.client_secret, None
        elif body.client_secret_env:
            values["client_secret"], values["client_secret_env"] = None, body.client_secret_env
        elif existing and (existing["client_secret"] or existing["client_secret_env"]):
            values["client_secret"] = existing["client_secret"]
            values["client_secret_env"] = existing["client_secret_env"]
        else:
            raise HTTPException(
                422, "Give the client secret, or the environment variable that holds it."
            )
    else:
        certificate = body.x509_cert or (existing["x509_cert"] if existing else None)
        if not body.entity_id or not body.sso_url or not certificate:
            raise HTTPException(
                422, "A SAML provider needs its entity ID, sign-in URL and certificate."
            )
        values["x509_cert"] = certificate
        values["client_secret"] = values["client_secret_env"] = None
    return values


@router.get("", response_model=SsoSettings)
async def read(request: Request, conn: Tx, caller: Caller, admin: Admin) -> SsoSettings:
    return await _load(conn, request)


@router.post("/providers", response_model=SsoSettings, status_code=201)
async def create_provider(
    body: SsoProviderInput, request: Request, conn: Tx, caller: Caller, admin: Admin
) -> SsoSettings:
    values = _columns(body, None)
    try:
        await conn.execute(
            f"insert into identity_provider (org_id, is_active, {', '.join(values)})"
            f" values (%(org)s, false, {', '.join(f'%({k})s' for k in values)})",
            {**values, "org": caller.org_id},
        )
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "A provider with that name already exists.") from None
    return await _load(conn, request)


async def _provider(conn: Tx, provider_id: uuid.UUID) -> dict[str, Any]:
    row = await (
        await conn.execute("select * from identity_provider where id=%s", (provider_id,))
    ).fetchone()
    if row is None:
        raise HTTPException(404, "No such provider.")
    return dict(row)


@router.put("/providers/{provider_id}", response_model=SsoSettings)
async def update_provider(
    provider_id: uuid.UUID,
    body: SsoProviderInput,
    request: Request,
    conn: Tx,
    caller: Caller,
    admin: Admin,
) -> SsoSettings:
    existing = await _provider(conn, provider_id)
    if existing["protocol"] != body.protocol:
        raise HTTPException(422, "A provider's protocol cannot change. Add a new provider.")
    values = _columns(body, existing)
    try:
        await conn.execute(
            f"update identity_provider set {', '.join(f'{k}=%({k})s' for k in values)}"
            " where id=%(id)s",
            {**values, "id": provider_id},
        )
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "A provider with that name already exists.") from None
    return await _load(conn, request)


class SsoActivation(BaseModel):
    is_active: bool


@router.put("/providers/{provider_id}/active", response_model=SsoSettings)
async def set_active(
    provider_id: uuid.UUID,
    body: SsoActivation,
    request: Request,
    conn: Tx,
    caller: Caller,
    admin: Admin,
) -> SsoSettings:
    await _provider(conn, provider_id)
    if body.is_active:
        verified = await (
            await conn.execute(
                "select 1 from sso_domain where identity_provider_id=%s"
                " and verified_at is not null",
                (provider_id,),
            )
        ).fetchone()
        if not verified:
            raise HTTPException(
                422, "Verify at least one email domain before switching sign-on on."
            )
    await conn.execute(
        "update identity_provider set is_active=%s where id=%s", (body.is_active, provider_id)
    )
    return await _load(conn, request)


@router.delete("/providers/{provider_id}", status_code=204)
async def delete_provider(
    provider_id: uuid.UUID, conn: Tx, caller: Caller, admin: Admin
) -> Response:
    await _provider(conn, provider_id)
    try:
        await conn.execute("delete from identity_provider where id=%s", (provider_id,))
    except psycopg.errors.ForeignKeyViolation:
        raise HTTPException(
            409, "People have signed in with this provider. Switch it off instead."
        ) from None
    return Response(status_code=204)


@router.post("/providers/{provider_id}/domains", response_model=SsoSettings, status_code=201)
async def add_domain(
    provider_id: uuid.UUID,
    body: SsoDomainInput,
    request: Request,
    conn: Tx,
    caller: Caller,
    admin: Admin,
) -> SsoSettings:
    await _provider(conn, provider_id)
    domain = body.domain.strip().lower().removeprefix("@")
    try:
        await conn.execute(
            "insert into sso_domain (org_id, identity_provider_id, domain, verification_token)"
            " values (%s,%s,%s,%s)",
            (caller.org_id, provider_id, domain, secrets.token_urlsafe(24)),
        )
    except psycopg.errors.UniqueViolation:
        # Domains are unique across organizations, so this may be someone else's.
        raise HTTPException(409, "That domain is already in use for single sign-on.") from None
    except psycopg.errors.CheckViolation:
        raise HTTPException(422, "Enter a domain like example.com.") from None
    return await _load(conn, request)


async def lookup_txt(name: str) -> list[str]:
    """The TXT records at a name. A module function so tests can stand in for DNS."""
    import dns.asyncresolver
    import dns.exception

    try:
        answer = await dns.asyncresolver.resolve(name, "TXT", lifetime=5)
    except dns.exception.DNSException:
        return []
    return [b"".join(record.strings).decode("utf-8", "replace") for record in answer]


@router.post("/domains/{domain_id}/verify", response_model=SsoSettings)
async def verify_domain(
    domain_id: uuid.UUID, request: Request, conn: Tx, caller: Caller, admin: Admin
) -> SsoSettings:
    row = await (
        await conn.execute("select * from sso_domain where id=%s", (domain_id,))
    ).fetchone()
    if row is None:
        raise HTTPException(404, "No such domain.")
    if row["verified_at"] is None:
        name, value = _record(str(row["domain"]), row["verification_token"])
        found = await lookup_txt(name)
        if value not in found:
            raise HTTPException(
                422,
                f"No TXT record at {name} with the value {value} yet. DNS changes can take a"
                " while to appear; try again in a few minutes.",
            )
        await conn.execute(
            "update sso_domain set verified_at=now() where id=%s", (domain_id,)
        )
    return await _load(conn, request)


@router.delete("/domains/{domain_id}", status_code=204)
async def delete_domain(
    domain_id: uuid.UUID, conn: Tx, caller: Caller, admin: Admin
) -> Response:
    row = await (
        await conn.execute(
            "select d.id, p.is_active, d.identity_provider_id from sso_domain d"
            " join identity_provider p on p.id = d.identity_provider_id where d.id=%s",
            (domain_id,),
        )
    ).fetchone()
    if row is None:
        raise HTTPException(404, "No such domain.")
    if row["is_active"]:
        others = await (
            await conn.execute(
                "select 1 from sso_domain where identity_provider_id=%s and id<>%s"
                " and verified_at is not null",
                (row["identity_provider_id"], domain_id),
            )
        ).fetchone()
        if not others:
            raise HTTPException(
                409, "This is the provider's only verified domain. Switch sign-on off first."
            )
    await conn.execute("delete from sso_domain where id=%s", (domain_id,))
    return Response(status_code=204)
