"""Passkeys (WebAuthn): adding one to an account, and signing in with it.

The browser asks the device to make or use a key pair for this site, and
sends back what the device signed. py_webauthn checks the signature, the
challenge, the site (relying party) and that the person was verified with a
fingerprint, face or PIN. Migration 0119 holds the public keys and challenges.

The relying party is the site's own host: the address in PUBLIC_BASE_URL or
saved under Integrations → Email, else the address the request came to. A
passkey made for one host does not work on another, so changing the site
address means adding passkeys again.
"""

from __future__ import annotations

import datetime as dt
import json
import secrets
import uuid
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers.exceptions import InvalidAuthenticationResponse, InvalidRegistrationResponse
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    AuthenticatorTransport,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from ats.core.email_config import site_address
from ats.db import Conn

CHALLENGE_TTL = dt.timedelta(minutes=5)
RP_NAME = "openATS"


class PasskeyRefused(Exception):
    """The device's answer did not check out, or the challenge was stale."""


@dataclass(frozen=True)
class RelyingParty:
    id: str
    origin: str


def relying_party(request_base: str) -> RelyingParty:
    """The site passkeys are made for and checked against."""
    base = (site_address() or request_base).rstrip("/")
    parts = urlsplit(base)
    host = (parts.hostname or "localhost").lower()
    origin = f"{parts.scheme}://{parts.netloc}"
    return RelyingParty(id=host, origin=origin)


async def _challenge(
    conn: Conn, purpose: str, user_id: uuid.UUID | None
) -> tuple[uuid.UUID, bytes]:
    challenge = secrets.token_bytes(32)
    # Old challenges are of no use to anyone; clear them as new ones are made.
    await conn.execute(
        "delete from passkey_challenge where expires_at < now() - interval '1 hour'"
    )
    row = await (
        await conn.execute(
            "insert into passkey_challenge (user_id, purpose, challenge, expires_at)"
            " values (%s, %s, %s, now() + %s) returning id",
            (user_id, purpose, challenge, CHALLENGE_TTL),
        )
    ).fetchone()
    assert row is not None
    return row["id"], challenge


async def _consume(
    conn: Conn, challenge_id: uuid.UUID, purpose: str, user_id: uuid.UUID | None
) -> bytes:
    row = await (
        await conn.execute(
            "update passkey_challenge set consumed_at = now()"
            " where id = %s and purpose = %s and consumed_at is null and expires_at > now()"
            "   and user_id is not distinct from %s"
            " returning challenge",
            (challenge_id, purpose, user_id),
        )
    ).fetchone()
    if row is None:
        raise PasskeyRefused("That request has expired. Try again.")
    return bytes(row["challenge"])


def _transports(values: list[str]) -> list[AuthenticatorTransport]:
    known = {t.value: t for t in AuthenticatorTransport}
    return [known[v] for v in values if v in known]


async def list_for(conn: Conn, user_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = await (
        await conn.execute(
            "select id, name, backed_up, created_at, last_used_at from user_passkey"
            " where user_id = %s order by created_at",
            (user_id,),
        )
    ).fetchall()
    return [dict(row) for row in rows]


async def registration_options(
    conn: Conn, user_id: uuid.UUID, email: str, full_name: str, rp: RelyingParty
) -> tuple[uuid.UUID, dict[str, Any]]:
    """What the browser passes to navigator.credentials.create()."""
    existing = await (
        await conn.execute(
            "select credential_id, transports from user_passkey where user_id = %s", (user_id,)
        )
    ).fetchall()
    challenge_id, challenge = await _challenge(conn, "register", user_id)
    options = generate_registration_options(
        rp_id=rp.id,
        rp_name=RP_NAME,
        user_id=user_id.bytes,
        user_name=email,
        user_display_name=full_name or email,
        challenge=challenge,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
        # The same device twice would only be a second name for one key.
        exclude_credentials=[
            PublicKeyCredentialDescriptor(
                id=bytes(row["credential_id"]), transports=_transports(row["transports"])
            )
            for row in existing
        ],
    )
    return challenge_id, json.loads(options_to_json(options))


async def finish_registration(
    conn: Conn,
    user_id: uuid.UUID,
    challenge_id: uuid.UUID,
    credential: dict[str, Any],
    name: str,
    rp: RelyingParty,
) -> uuid.UUID:
    """Check the device's new passkey and keep its public key."""
    challenge = await _consume(conn, challenge_id, "register", user_id)
    try:
        verified = verify_registration_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=rp.id,
            expected_origin=rp.origin,
            require_user_verification=True,
        )
    except InvalidRegistrationResponse as exc:
        raise PasskeyRefused(f"The device's answer did not check out: {exc}") from None
    transports = [
        str(t)
        for t in (credential.get("response") or {}).get("transports") or []
        if isinstance(t, str)
    ][:6]
    row = await (
        await conn.execute(
            "select add_passkey(%s, %s, %s, %s, %s, %s) as id",
            (
                verified.credential_id,
                verified.credential_public_key,
                verified.sign_count,
                transports,
                bool(verified.credential_backed_up),
                name,
            ),
        )
    ).fetchone()
    assert row is not None
    return uuid.UUID(str(row["id"]))


async def sign_in_options(conn: Conn, rp: RelyingParty) -> tuple[uuid.UUID, dict[str, Any]]:
    """What the browser passes to navigator.credentials.get(). Any passkey for this site."""
    challenge_id, challenge = await _challenge(conn, "sign_in", None)
    options = generate_authentication_options(
        rp_id=rp.id,
        challenge=challenge,
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    return challenge_id, json.loads(options_to_json(options))


async def finish_sign_in(
    conn: Conn, challenge_id: uuid.UUID, credential: dict[str, Any], rp: RelyingParty
) -> uuid.UUID:
    """Whose passkey this is, once its signature checks out."""
    challenge = await _consume(conn, challenge_id, "sign_in", None)
    raw_id = str(credential.get("rawId") or credential.get("id") or "")
    try:
        from webauthn.helpers import base64url_to_bytes

        credential_id = base64url_to_bytes(raw_id)
    except (ValueError, TypeError):
        raise PasskeyRefused("That passkey is not one this site knows.") from None
    stored = await (
        await conn.execute(
            "select id, user_id, public_key, sign_count from user_passkey"
            " where credential_id = %s",
            (credential_id,),
        )
    ).fetchone()
    if stored is None:
        raise PasskeyRefused("That passkey is not one this site knows. It may have been removed.")
    try:
        verified = verify_authentication_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=rp.id,
            expected_origin=rp.origin,
            credential_public_key=bytes(stored["public_key"]),
            credential_current_sign_count=int(stored["sign_count"]),
            require_user_verification=True,
        )
    except InvalidAuthenticationResponse as exc:
        raise PasskeyRefused(f"That passkey could not sign you in: {exc}") from None
    await conn.execute(
        "update user_passkey set sign_count = %s, last_used_at = now() where id = %s",
        (verified.new_sign_count, stored["id"]),
    )
    return uuid.UUID(str(stored["user_id"]))
