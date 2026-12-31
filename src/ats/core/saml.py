"""SP-initiated SAML sign-in with strict validation and pinned IdP certificates."""

from __future__ import annotations

import datetime as dt
import secrets
from typing import Any
from urllib.parse import urlsplit

from onelogin.saml2.auth import OneLogin_Saml2_Auth
from onelogin.saml2.settings import OneLogin_Saml2_Settings

from ats.core.email_config import site_address
from ats.core.sso import LOGIN_REQUEST_TTL, Assertion, Authorization, Provider, SsoError
from ats.db import Conn


def configuration(provider: Provider) -> dict[str, Any]:
    base = site_address()
    url = urlsplit(base)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.query
        or url.fragment
        or url.username
        or url.password
    ):
        raise SsoError(
            "SAML needs the site address (Integrations → Email) set to the external HTTPS address."
        )
    endpoint = urlsplit(provider.sso_url)
    if provider.protocol != "saml" or endpoint.scheme != "https" or not endpoint.hostname:
        raise SsoError("Configure a SAML provider with an HTTPS sign-in endpoint.")
    return {
        "strict": True,
        "debug": False,
        "sp": {
            "entityId": f"{base}/api/auth/sso/saml/{provider.provider_id}/metadata",
            "assertionConsumerService": {
                "url": f"{base}/api/auth/sso/saml/callback",
                "binding": "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST",
            },
            "NameIDFormat": "urn:oasis:names:tc:SAML:2.0:nameid-format:persistent",
        },
        "idp": {
            "entityId": provider.entity_id,
            "x509cert": provider.x509_cert,
            "singleSignOnService": {
                "url": provider.sso_url,
                "binding": "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect",
            },
        },
        "security": {
            "wantMessagesSigned": True,
            "wantAssertionsSigned": True,
            "wantNameId": True,
            "wantAttributeStatement": True,
            "requestedAuthnContext": False,
            "rejectDeprecatedAlgorithm": True,
            "rejectUnsolicitedResponsesWithInResponseTo": True,
            "allowSingleLabelDomains": False,
        },
    }


def client(provider: Provider, post: dict[str, str] | None = None) -> Any:
    config = configuration(provider)
    consumer = urlsplit(config["sp"]["assertionConsumerService"]["url"])
    return OneLogin_Saml2_Auth(
        {
            "https": "on",
            "http_host": consumer.netloc,
            "script_name": consumer.path,
            "get_data": {},
            "post_data": post or {},
        },
        old_settings=config,
    )


def metadata(provider: Provider) -> str:
    try:
        config = OneLogin_Saml2_Settings(configuration(provider))
        result = config.get_sp_metadata()
        if config.validate_metadata(result):
            raise SsoError("The SAML service-provider configuration is invalid.")
        return result.decode() if isinstance(result, bytes) else str(result)
    except SsoError:
        raise
    except Exception as exc:
        raise SsoError("The SAML configuration is invalid.") from exc


async def begin(
    conn: Conn, provider: Provider, *, redirect_to: str | None, ip_address: str | None
) -> Authorization:
    state = secrets.token_urlsafe(32)
    try:
        toolkit = client(provider)
        url = toolkit.login(return_to=state)
        request_id = toolkit.get_last_request_id()
    except SsoError:
        raise
    except Exception as exc:
        raise SsoError("Could not create the SAML sign-in request.") from exc
    if not request_id:
        raise SsoError("The SAML sign-in request has no identifier.")
    await conn.execute(
        "insert into sso_login_request(identity_provider_id,state,nonce,code_verifier,"
        "redirect_to,expires_at,ip_address) values(%s,%s,%s,'',%s,%s,%s)",
        (
            provider.provider_id,
            state,
            request_id,
            redirect_to,
            dt.datetime.now(dt.UTC) + LOGIN_REQUEST_TTL,
            ip_address,
        ),
    )
    return Authorization(url=str(url), state=state)


def verify(provider: Provider, response: str, request_id: str) -> Assertion:
    try:
        toolkit = client(provider, {"SAMLResponse": response})
        toolkit.process_response(request_id=request_id)
        if toolkit.get_errors() or not toolkit.is_authenticated():
            raise SsoError("The SAML response could not be verified.")
        # The toolkit allows absent InResponseTo; this app only accepts replies
        # to its own requests, including the signed response-level binding.
        if toolkit.get_last_response_in_response_to() != request_id:
            raise SsoError("The SAML response does not match this sign-in request.")
        subject = toolkit.get_nameid()
        emails = toolkit.get_attribute(provider.claim_email) or []
        names = toolkit.get_attribute(provider.claim_name) or []
        if not subject or len(subject) > 1000 or len(emails) != 1:
            raise SsoError("SAML must provide a persistent subject and one email address.")
        email = str(emails[0]).strip().lower()
        if len(email) > 320 or email.count("@") != 1 or any(c.isspace() for c in email):
            raise SsoError("The identity provider returned an invalid email address.")
        return Assertion(
            subject=str(subject),
            email=email,
            full_name=str(names[0])[:300] if len(names) == 1 else email,
        )
    except SsoError:
        raise
    except Exception as exc:
        raise SsoError("The SAML response could not be verified.") from exc
