"""Single sign-on endpoints.

Three of them. Ask where an address should sign in, start the flow, and receive
the provider's callback.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import secrets
import uuid
from typing import Literal
from urllib.parse import parse_qs

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import RedirectResponse, Response
from pydantic import BaseModel, Field

from ats.api.deps import cookie_kwargs
from ats.core import auth, saml, sso
from ats.core.email_config import site_address
from ats.db import unscoped_tx

router = APIRouter(prefix="/auth/sso", tags=["auth"])
SSO_COOKIE = "ats_sso_state"
SAML_COOKIE = "ats_saml_state"


def _callback_url(request: Request) -> str:
    """The redirect URI, which must match what is registered at the provider.

    Taken from configuration rather than from the request when set, because
    Host and X-Forwarded-Host are attacker-controlled and this value ends up in
    an authorization request.
    """
    resolved = request.url_for("sso_callback")
    base = site_address()
    # Take the path from the router so a prefix change cannot leave this
    # pointing at an endpoint that no longer exists.
    return f"{base.rstrip('/')}{resolved.path}" if base else str(resolved)


class DiscoveryRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)


class DiscoveryResponse(BaseModel):
    single_sign_on: bool
    organization: str | None = None
    start_url: str | None = None
    # "google" or "microsoft" when the provider is one of theirs, so the button
    # can say so. Anything else stays "single sign-on".
    brand: Literal["google", "microsoft"] | None = None


class SignInOption(BaseModel):
    name: str
    brand: Literal["google", "microsoft"] | None = None
    start_url: str


class SignInOptions(BaseModel):
    providers: list[SignInOption]


@router.post("/discover", response_model=DiscoveryResponse)
async def discover(body: DiscoveryRequest, request: Request) -> DiscoveryResponse:
    """Does this address sign in through an identity provider, and which one?

    Answering truthfully here does leak which domains are configured. That is
    unavoidable for a sign-in form that routes by address, and it is a far
    weaker signal than naming individual accounts.
    """
    async with unscoped_tx() as conn:
        try:
            provider = await sso.provider_for_email(conn, body.email)
        except sso.NoProviderConfigured:
            return DiscoveryResponse(single_sign_on=False)
        except sso.SsoError as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None

    # Built from the router rather than written out, so mounting the API
    # somewhere else cannot leave the sign-in button pointing at nothing.
    start_path = request.url_for("sso_start").path
    return DiscoveryResponse(
        single_sign_on=True,
        organization=provider.org_slug,
        start_url=f"{start_path}?provider_id={provider.provider_id}",
        brand=sso.brand(provider.issuer, provider.sso_url),
    )


@router.get("/options", response_model=SignInOptions)
async def options(request: Request) -> SignInOptions:
    """Buttons the sign-in page can show before an address is typed.

    Only an install with one organization gets any: naming a company's identity
    provider up front is harmless there, and would tell a stranger who the
    tenants are anywhere else. The database function makes that decision.
    """
    async with unscoped_tx() as conn:
        found = await sso.sign_in_options(conn)
    start_path = request.url_for("sso_start").path
    return SignInOptions(
        providers=[
            SignInOption(
                name=option.name,
                brand=option.brand,
                start_url=f"{start_path}?provider_id={option.provider_id}",
            )
            for option in found
        ]
    )


@router.get("/start", name="sso_start")
async def start(
    request: Request,
    provider_id: uuid.UUID | None = None,
    email: str | None = None,
    redirect_to: str | None = None,
) -> RedirectResponse:
    """Begin the flow and send the browser to the identity provider."""
    if provider_id is None and not email:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Name either a provider or an email address."
        )

    # Only relative paths. An open redirect on a login endpoint is how a
    # convincing phishing page gets your own domain in the address bar.
    if redirect_to and (
        not redirect_to.startswith("/")
        or redirect_to.startswith("//")
        or "\\" in redirect_to
        or any(ord(c) < 32 for c in redirect_to)
    ):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "redirect_to must be a relative path.")

    async with unscoped_tx() as conn:
        try:
            provider = (
                await sso.provider_by_id(conn, provider_id)
                if provider_id is not None
                else await sso.provider_for_email(conn, str(email))
            )
            if provider.protocol == "saml":
                authorization = await saml.begin(
                    conn,
                    provider,
                    redirect_to=redirect_to,
                    ip_address=request.client.host if request.client else None,
                )
            else:
                authorization = await sso.begin(
                    conn,
                    provider,
                    _callback_url(request),
                    redirect_to=redirect_to,
                    ip_address=request.client.host if request.client else None,
                )
        except sso.NoProviderConfigured as exc:
            raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from None
        except sso.SsoError as exc:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from None

    response = RedirectResponse(authorization.url, status_code=status.HTTP_303_SEE_OTHER)
    flags = cookie_kwargs(600)
    flags["key"] = SSO_COOKIE
    if provider.protocol == "saml":
        # SAML returns via a cross-site POST. Only this short-lived correlation
        # cookie needs SameSite=None; the application session remains Lax.
        flags.update(key=SAML_COOKIE, samesite="none", secure=True)
    response.set_cookie(value=authorization.state, **flags)  # type: ignore[arg-type]
    return response


@router.get("/callback", name="sso_callback")
async def callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    error_description: str | None = None,
) -> RedirectResponse:
    """Receive the provider's answer, verify it, and issue our own session."""
    if error:
        # The provider's text is shown to the user, so keep it out of the log
        # line and out of any HTML we generate.
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            f"The identity provider refused the sign-in ({error}).",
        )
    if not code or not state:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "That callback is incomplete.")
    browser_state = request.cookies.get(SSO_COOKIE, "")
    if not browser_state or not secrets.compare_digest(state.encode(), browser_state.encode()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Start sign-in in this browser first.")

    try:
        async with unscoped_tx() as conn:
            pending = await sso.consume_request(conn, state)
    except sso.SsoError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from None

    # Consume before contacting the provider so a failed exchange cannot restore state.
    async with unscoped_tx() as conn:
        try:
            provider = await sso.provider_by_id(
                conn, uuid.UUID(str(pending["identity_provider_id"]))
            )
            if provider.protocol != "oidc":
                raise sso.SsoError("This sign-in request uses a different protocol.")
            document = await sso.discover(provider.issuer)
            tokens = await sso.exchange_code(
                provider,
                document,
                code,
                _callback_url(request),
                str(pending["code_verifier"]),
            )
            assertion = await sso.verify_id_token(
                provider, document, tokens["id_token"], str(pending["nonce"])
            )
            user_id = await sso.provision(conn, provider, assertion)
            token, expires = await auth.issue_session(
                conn,
                user_id,
                provider.org_id,
                ip_address=request.client.host if request.client else None,
                user_agent=request.headers.get("user-agent"),
            )
        except sso.SsoError as exc:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from None
        except auth.SessionInvalid as exc:
            raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from None

    destination = str(pending["redirect_to"] or "/")
    response = RedirectResponse(destination, status_code=status.HTTP_303_SEE_OTHER)
    max_age = int((expires - dt.datetime.now(dt.UTC)).total_seconds())
    response.set_cookie(value=token, **cookie_kwargs(max_age))  # type: ignore[arg-type]
    response.delete_cookie(SSO_COOKIE, path="/")
    return response


@router.get("/saml/{provider_id}/metadata")
async def saml_metadata(provider_id: uuid.UUID) -> Response:
    try:
        async with unscoped_tx() as conn:
            provider = await sso.provider_by_id(conn, provider_id)
        return Response(saml.metadata(provider), media_type="application/samlmetadata+xml")
    except sso.SsoError as exc:
        raise HTTPException(400, str(exc)) from None


@router.post("/saml/callback")
async def saml_callback(request: Request) -> RedirectResponse:
    if (
        request.headers.get("content-type", "").split(";", 1)[0]
        != "application/x-www-form-urlencoded"
    ):
        raise HTTPException(415, "SAML callbacks require a form POST.")
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > 1024 * 1024:
            raise HTTPException(413, "The SAML response is too large.")
    try:
        fields = parse_qs(raw.decode("utf-8"), max_num_fields=4)
    except (ValueError, UnicodeError):
        raise HTTPException(400, "Invalid SAML callback.") from None
    states, responses = fields.get("RelayState", []), fields.get("SAMLResponse", [])
    if len(states) != 1 or len(responses) != 1:
        raise HTTPException(400, "The SAML callback is incomplete or duplicated.")
    state = states[0]
    cookie = request.cookies.get(SAML_COOKIE, "")
    if not cookie or not secrets.compare_digest(state.encode(), cookie.encode()):
        raise HTTPException(401, "Start sign-in in this browser first.")
    try:
        # Commit consumption before validation, including on failed assertions.
        async with unscoped_tx() as conn:
            pending = await sso.consume_request(conn, state)
        async with unscoped_tx() as conn:
            provider = await sso.provider_by_id(conn, pending["identity_provider_id"])
            assertion = await asyncio.to_thread(
                saml.verify, provider, responses[0], pending["nonce"]
            )
            user_id = await sso.provision(conn, provider, assertion)
            token, expires = await auth.issue_session(
                conn,
                user_id,
                provider.org_id,
                ip_address=request.client.host if request.client else None,
                user_agent=request.headers.get("user-agent"),
            )
    except sso.SsoError as exc:
        raise HTTPException(401, str(exc)) from None
    except auth.SessionInvalid as exc:
        raise HTTPException(403, str(exc)) from None
    response = RedirectResponse(str(pending["redirect_to"] or "/"), status_code=303)
    age = int((expires - dt.datetime.now(dt.UTC)).total_seconds())
    response.set_cookie(value=token, **cookie_kwargs(age))  # type: ignore[arg-type]
    response.delete_cookie(SAML_COOKIE, path="/")
    return response
