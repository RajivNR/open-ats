"""OpenID Connect single sign-on.

The authorization code flow with PKCE, and nothing clever. What matters here is
not the redirect dance but what happens to the token that comes back, so the
checks are written out one at a time rather than delegated to a library's
defaults.

Every one of these has been a real breach in someone's product:

- The signature must verify against a key from the issuer's own JWKS. Accepting
  an unsigned token, or one using the `none` algorithm, hands anyone an account.
- `iss` must equal the configured issuer. Without it, a token from any provider
  we have ever talked to is accepted.
- `aud` must contain our client id. Without it, a token minted for a different
  application at the same provider works here.
- `nonce` must match the one we generated. Without it, an id_token captured
  elsewhere can be replayed.
- `exp` must be in the future, with only a small clock skew allowed.
- `state` must match an unconsumed request we started. That is the cross-site
  request forgery defence, and consuming it is what stops a replayed callback.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import math
import os
import secrets
import time
import uuid
from base64 import urlsafe_b64encode
from dataclasses import dataclass, replace
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx
from joserfc import jwt
from joserfc.errors import JoseError
from joserfc.jwk import KeySet
from psycopg.rows import DictRow

from ats.db import Conn

# Discovery documents and signing keys change rarely and are fetched on every
# login otherwise. Cached in-process with a short life so a key rotation is
# picked up without a restart.
_DISCOVERY_TTL = 300.0
_discovery_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_jwks_cache: dict[str, tuple[float, Any]] = {}

# Asymmetric only. A symmetric algorithm here would mean verifying with a key
# the provider also uses to sign, which JWKS does not give us anyway.
SIGNING_ALGORITHMS = ["RS256", "RS384", "RS512", "ES256", "ES384", "ES512", "PS256"]

LOGIN_REQUEST_TTL = dt.timedelta(minutes=10)
CLOCK_SKEW = dt.timedelta(seconds=60)


class SsoError(Exception):
    """Anything that stops a single sign-on attempt."""


class NoProviderConfigured(SsoError):
    pass


@dataclass(frozen=True, slots=True)
class Provider:
    provider_id: uuid.UUID
    org_id: uuid.UUID
    org_slug: str
    protocol: str
    issuer: str
    client_id: str
    client_secret: str | None
    scopes: str
    claim_email: str
    claim_name: str
    jit_provisioning: bool
    entity_id: str = ""
    sso_url: str = ""
    x509_cert: str = ""

    @classmethod
    def from_row(cls, row: DictRow) -> Provider:
        # A secret named in the environment wins over one in the database, so a
        # deployment can keep it out of Postgres entirely.
        secret = row["client_secret"]
        if row["client_secret_env"]:
            secret = os.environ.get(str(row["client_secret_env"]))
            if not secret:
                raise SsoError(
                    f"Environment variable {row['client_secret_env']!r} is not set, "
                    "and the provider is configured to read its secret from it."
                )
        return cls(
            provider_id=uuid.UUID(str(row["provider_id"])),
            org_id=uuid.UUID(str(row["org_id"])),
            org_slug=str(row["org_slug"]),
            protocol=str(row["protocol"]),
            issuer=str(row["issuer"]),
            client_id=str(row["client_id"]),
            client_secret=secret,
            scopes=str(row["scopes"]),
            claim_email=str(row["claim_email"]),
            claim_name=str(row["claim_name"]),
            jit_provisioning=bool(row["jit_provisioning"]),
        )


def email_domain(email: str) -> str:
    _, _, domain = email.strip().lower().rpartition("@")
    if not domain:
        raise SsoError("That does not look like an email address.")
    return domain


async def provider_for_email(conn: Conn, email: str) -> Provider:
    row = await (
        await conn.execute("select * from sso_provider_for_domain(%s)", (email_domain(email),))
    ).fetchone()
    if row is None:
        raise NoProviderConfigured("No single sign-on is configured for that domain.")
    return await _complete_provider(conn, row)


async def provider_by_id(conn: Conn, provider_id: uuid.UUID) -> Provider:
    row = await (await conn.execute("select * from sso_provider(%s)", (provider_id,))).fetchone()
    if row is None:
        raise NoProviderConfigured("That identity provider is not active.")
    return await _complete_provider(conn, row)


async def _complete_provider(conn: Conn, row: DictRow) -> Provider:
    provider = Provider.from_row(row)
    if provider.protocol == "saml":
        saml = await (
            await conn.execute("select * from saml_provider_settings(%s)", (provider.provider_id,))
        ).fetchone()
        if not saml:
            raise NoProviderConfigured("That SAML identity provider is not active.")
        provider = replace(
            provider,
            entity_id=saml["entity_id"],
            sso_url=saml["sso_url"],
            x509_cert=saml["x509_cert"],
        )
    return provider


# ---------------------------------------------------------------------------
# Which sign-in button to show
# ---------------------------------------------------------------------------

_GOOGLE_HOSTS = frozenset({"accounts.google.com"})
_MICROSOFT_HOSTS = frozenset(
    {
        "login.microsoftonline.com",
        "login.microsoftonline.us",
        "login.partner.microsoftonline.cn",
        "login.windows.net",
        "sts.windows.net",
    }
)


Brand = Literal["google", "microsoft"]


def brand(issuer: str | None, sso_url: str | None = None) -> Brand | None:
    """Return "google" or "microsoft" when the provider is one of theirs.

    Read from the host of the address the provider was registered with, matched
    whole: a look-alike such as accounts.google.com.example.net is not Google.
    It only chooses the wording and mark on a button; it grants nothing.
    """
    for address in (issuer, sso_url):
        host = (urlsplit(address or "").hostname or "").lower()
        if host in _GOOGLE_HOSTS:
            return "google"
        if host in _MICROSOFT_HOSTS:
            return "microsoft"
    return None


@dataclass(frozen=True, slots=True)
class SignInOption:
    provider_id: uuid.UUID
    name: str
    brand: Brand | None


async def sign_in_options(conn: Conn) -> list[SignInOption]:
    """Providers the sign-in page may name up front; none on a shared install."""
    rows = await (await conn.execute("select * from sso_sign_in_options()")).fetchall()
    return [
        SignInOption(
            provider_id=uuid.UUID(str(row["provider_id"])),
            name=str(row["name"]),
            brand=brand(row["issuer"], row["sso_url"]),
        )
        for row in rows
    ]


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------


async def discover(issuer: str) -> dict[str, Any]:
    now = time.monotonic()
    cached = _discovery_cache.get(issuer)
    if cached and cached[0] > now:
        return cached[1]

    url = issuer.rstrip("/") + "/.well-known/openid-configuration"
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.get(url)
    if response.status_code != 200:
        raise SsoError(f"Could not read the discovery document at {url}.")
    document: dict[str, Any] = response.json()

    # The document says who it is for. If that disagrees with where we fetched
    # it from, something is redirecting us and nothing here can be trusted.
    if document.get("issuer") != issuer:
        raise SsoError("The discovery document's issuer does not match the configured one.")

    for required in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        if not document.get(required):
            raise SsoError(f"The discovery document is missing {required}.")

    _discovery_cache[issuer] = (now + _DISCOVERY_TTL, document)
    return document


async def signing_keys(jwks_uri: str) -> Any:
    now = time.monotonic()
    cached = _jwks_cache.get(jwks_uri)
    if cached and cached[0] > now:
        return cached[1]

    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.get(jwks_uri)
    if response.status_code != 200:
        raise SsoError("Could not read the provider's signing keys.")
    keys = KeySet.import_key_set(response.json())
    _jwks_cache[jwks_uri] = (now + _DISCOVERY_TTL, keys)
    return keys


def clear_caches() -> None:
    """Used by tests, and after changing a provider's issuer."""
    _discovery_cache.clear()
    _jwks_cache.clear()


# ---------------------------------------------------------------------------
# Starting a login
# ---------------------------------------------------------------------------


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


@dataclass(frozen=True, slots=True)
class Authorization:
    url: str
    state: str


async def begin(
    conn: Conn,
    provider: Provider,
    redirect_uri: str,
    *,
    redirect_to: str | None = None,
    ip_address: str | None = None,
) -> Authorization:
    """Record the request and build the URL to send the browser to."""
    from urllib.parse import urlencode

    document = await discover(provider.issuer)
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier, challenge = _pkce_pair()

    await conn.execute(
        """
        insert into sso_login_request (identity_provider_id, state, nonce, code_verifier,
                                       redirect_to, expires_at, ip_address)
        values (%s,%s,%s,%s,%s,%s,%s)
        """,
        (
            provider.provider_id,
            state,
            nonce,
            verifier,
            redirect_to,
            dt.datetime.now(dt.UTC) + LOGIN_REQUEST_TTL,
            ip_address,
        ),
    )

    query = urlencode(
        {
            "response_type": "code",
            "client_id": provider.client_id,
            "redirect_uri": redirect_uri,
            "scope": provider.scopes,
            "state": state,
            "nonce": nonce,
            # PKCE. Not strictly required for a confidential client, but it
            # closes code interception at no cost.
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    return Authorization(url=f"{document['authorization_endpoint']}?{query}", state=state)


async def consume_request(conn: Conn, state: str) -> DictRow:
    """Claim a pending login request exactly once.

    The update is the claim: `consumed_at is null` in the WHERE means two
    concurrent callbacks cannot both succeed, without needing a lock.
    """
    row = await (
        await conn.execute(
            """
            update sso_login_request
               set consumed_at = now()
             where state = %s and consumed_at is null and expires_at > now()
             returning id, identity_provider_id, nonce, code_verifier, redirect_to
            """,
            (state,),
        )
    ).fetchone()
    if row is None:
        raise SsoError("That sign-in request is unknown, already used, or expired.")
    return row


# ---------------------------------------------------------------------------
# Finishing a login
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Assertion:
    subject: str
    email: str
    full_name: str


async def exchange_code(
    provider: Provider, document: dict[str, Any], code: str, redirect_uri: str, verifier: str
) -> dict[str, Any]:
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": provider.client_id,
        "code_verifier": verifier,
    }
    if provider.client_secret:
        data["client_secret"] = provider.client_secret

    async with httpx.AsyncClient(timeout=15.0) as client:
        response = await client.post(
            document["token_endpoint"],
            data=data,
            headers={"Accept": "application/json"},
        )
    if response.status_code != 200:
        # The provider's error body can contain the code; do not echo it back.
        raise SsoError("The identity provider rejected the authorization code.")
    payload: dict[str, Any] = response.json()
    if "id_token" not in payload:
        raise SsoError("The identity provider returned no id_token.")
    return payload


async def verify_id_token(
    provider: Provider, document: dict[str, Any], id_token: str, nonce: str
) -> Assertion:
    """Validate the token and pull out who it says this is.

    Each check is separate and each failure message is generic, because a
    detailed reason tells whoever is probing which check to work around next.
    """
    keys = await signing_keys(document["jwks_uri"])

    try:
        # An explicit algorithm allow-list. Without it a token can nominate its
        # own algorithm, which is how the `none` and HMAC-confusion attacks
        # work: the attacker signs with the public key and asks us to verify
        # symmetrically.
        token = jwt.decode(id_token, keys, algorithms=SIGNING_ALGORITHMS)
    except (JoseError, ValueError) as exc:
        raise SsoError("The identity token's signature is not valid.") from exc

    claims = token.claims

    if claims.get("iss") != provider.issuer:
        raise SsoError("The identity token came from the wrong issuer.")

    audience = claims.get("aud")
    audiences = audience if isinstance(audience, list) else [audience]
    if not all(isinstance(a, str) and a for a in audiences) or provider.client_id not in audiences:
        raise SsoError("The identity token was not issued for this application.")

    # azp matters when the token carries several audiences: it names the party
    # the token is actually for, and it has to be us.
    if (len(audiences) > 1 and claims.get("azp") != provider.client_id) or (
        claims.get("azp") is not None and claims["azp"] != provider.client_id
    ):
        raise SsoError("The identity token was not issued for this application.")

    if claims.get("nonce") != nonce:
        raise SsoError("The identity token does not match this sign-in request.")

    def numeric_date(name: str) -> float:
        value = claims.get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise SsoError("The identity token has invalid timestamps.")
        try:
            number = float(value)
        except OverflowError as exc:
            raise SsoError("The identity token has invalid timestamps.") from exc
        if not math.isfinite(number):
            raise SsoError("The identity token has invalid timestamps.")
        return number

    now = dt.datetime.now(dt.UTC).timestamp()
    skew = CLOCK_SKEW.total_seconds()
    expiry = numeric_date("exp")
    if expiry + skew <= now:
        raise SsoError("The identity token has expired.")

    issued = numeric_date("iat")
    if issued - skew > now or ("nbf" in claims and numeric_date("nbf") - skew > now):
        raise SsoError("The identity token is not valid yet.")
    if issued > expiry:
        raise SsoError("The identity token has invalid timestamps.")

    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject.strip():
        raise SsoError("The identity token has no subject.")

    email = claims.get(provider.claim_email) or claims.get("email")
    if not isinstance(email, str) or not email.strip():
        raise SsoError(
            f"The identity token carries no {provider.claim_email!r} claim, so there is "
            "no address to match an account against."
        )

    # An unverified address is an account takeover waiting to happen: at some
    # providers a user can set any address they like until it is confirmed.
    if claims.get("email_verified") is not True:
        raise SsoError("The identity provider has not verified that email address.")
    if len(email.strip().split("@")) != 2 or any(c.isspace() for c in email.strip()):
        raise SsoError("The identity token has an invalid email address.")

    name = claims.get(provider.claim_name) or claims.get("name") or ""

    return Assertion(subject=str(subject), email=str(email).strip().lower(), full_name=str(name))


async def provision(conn: Conn, provider: Provider, assertion: Assertion) -> uuid.UUID:
    """Turn a verified assertion into a user id."""
    import psycopg

    try:
        row = await (
            await conn.execute(
                "select sso_provision_user(%s,%s,%s,%s) as user_id",
                (
                    provider.provider_id,
                    assertion.subject,
                    assertion.email,
                    assertion.full_name,
                ),
            )
        ).fetchone()
    except psycopg.Error as exc:
        if "does not create them" in str(exc):
            raise SsoError(
                "There is no account for that address, and this identity provider "
                "is not allowed to create one."
            ) from None
        if isinstance(exc, (psycopg.errors.RestrictViolation, psycopg.errors.RaiseException)):
            raise SsoError("This identity cannot sign in to this organization.") from None
        raise
    assert row is not None
    return uuid.UUID(str(row["user_id"]))
