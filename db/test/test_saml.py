"""Real XML signatures, request binding, and the HTTP SAML login boundary."""

from __future__ import annotations

import base64
import datetime as dt
import uuid
from dataclasses import replace
from urllib.parse import parse_qs, urlsplit
from xml.sax.saxutils import escape

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from onelogin.saml2.utils import OneLogin_Saml2_Utils
from test_http import http as http

from ats.config import settings
from ats.core import saml
from ats.core.sso import Provider, SsoError


@pytest.fixture(scope="module")
def signing_material():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "openATS test IdP")])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    return (
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode(),
        cert.public_bytes(serialization.Encoding.PEM).decode(),
    )


@pytest.fixture
def saml_provider(signing_material, monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://ats.example.test")
    settings.cache_clear()
    yield Provider(
        provider_id=uuid.uuid4(),
        org_id=uuid.uuid4(),
        org_slug="acme",
        protocol="saml",
        issuer="",
        client_id="",
        client_secret=None,
        scopes="",
        claim_email="email",
        claim_name="name",
        jit_provisioning=True,
        entity_id="https://idp.example.test",
        sso_url="https://idp.example.test/login",
        x509_cert=signing_material[1],
    )
    settings.cache_clear()


def signed_response(
    provider,
    material,
    request_id,
    *,
    email="person@example.test",
    audience=None,
    destination=None,
    expired=False,
    future=False,
    unsigned=False,
    omit_request=False,
    issuer=None,
):
    config = saml.configuration(provider)["sp"]
    consumer = destination or config["assertionConsumerService"]["url"]
    audience = audience or config["entityId"]
    issuer = issuer or provider.entity_id
    now = dt.datetime.now(dt.UTC)

    def stamp(value):
        return value.strftime("%Y-%m-%dT%H:%M:%SZ")

    persistent = "urn:oasis:names:tc:SAML:2.0:nameid-format:persistent"
    auth_context = "urn:oasis:names:tc:SAML:2.0:ac:classes:PasswordProtectedTransport"
    start = stamp(now + dt.timedelta(minutes=10) if future else now - dt.timedelta(minutes=1))
    end = stamp(now - dt.timedelta(minutes=10) if expired else now + dt.timedelta(minutes=5))
    assertion = f'''<saml:Assertion xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion"
      ID="_{uuid.uuid4().hex}" Version="2.0" IssueInstant="{stamp(now)}">
      <saml:Issuer>{escape(issuer)}</saml:Issuer>
      <saml:Subject><saml:NameID Format="{persistent}">subject-1</saml:NameID>
        <saml:SubjectConfirmation Method="urn:oasis:names:tc:SAML:2.0:cm:bearer">
          <saml:SubjectConfirmationData InResponseTo="{request_id}"
            Recipient="{consumer}" NotOnOrAfter="{end}"/>
        </saml:SubjectConfirmation></saml:Subject>
      <saml:Conditions NotBefore="{start}" NotOnOrAfter="{end}">
        <saml:AudienceRestriction><saml:Audience>{escape(audience)}</saml:Audience></saml:AudienceRestriction>
      </saml:Conditions>
      <saml:AuthnStatement AuthnInstant="{stamp(now)}" SessionIndex="session-1">
        <saml:AuthnContext><saml:AuthnContextClassRef>{auth_context}</saml:AuthnContextClassRef>
        </saml:AuthnContext>
      </saml:AuthnStatement>
      <saml:AttributeStatement><saml:Attribute Name="email">
        <saml:AttributeValue>{escape(email)}</saml:AttributeValue></saml:Attribute>
        <saml:Attribute Name="name"><saml:AttributeValue>Test Person</saml:AttributeValue>
        </saml:Attribute>
      </saml:AttributeStatement></saml:Assertion>'''
    if not unsigned:
        assertion = OneLogin_Saml2_Utils.add_sign(assertion, *material).decode()
    binding = "" if omit_request else f' InResponseTo="{request_id}"'
    response = f'''<samlp:Response xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol"
        xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion" ID="_{uuid.uuid4().hex}"
        Version="2.0" IssueInstant="{stamp(now)}" Destination="{consumer}"{binding}>
      <saml:Issuer>{escape(issuer)}</saml:Issuer>
      <samlp:Status><samlp:StatusCode Value="urn:oasis:names:tc:SAML:2.0:status:Success"/>
      </samlp:Status>
      {assertion}</samlp:Response>'''
    xml = response.encode() if unsigned else OneLogin_Saml2_Utils.add_sign(response, *material)
    return base64.b64encode(xml).decode()


def test_saml_accepts_signed_response_and_exposes_metadata(saml_provider, signing_material):
    toolkit = saml.client(
        saml_provider,
        {"SAMLResponse": signed_response(saml_provider, signing_material, "_request")},
    )
    toolkit.process_response(request_id="_request")
    assert not toolkit.get_errors(), toolkit.get_last_error_reason()
    assert saml.client(saml_provider).login(return_to="state")
    result = saml.verify(
        saml_provider, signed_response(saml_provider, signing_material, "_request"), "_request"
    )
    assert result.subject == "subject-1" and result.email == "person@example.test"
    assert "AssertionConsumerService" in saml.metadata(saml_provider)


@pytest.mark.parametrize(
    "changes",
    [
        {"audience": "https://other.example.test"},
        {"destination": "https://other.example.test/acs"},
        {"issuer": "https://other-idp.example.test"},
        {"expired": True},
        {"future": True},
        {"unsigned": True},
        {"omit_request": True},
    ],
)
def test_saml_rejects_invalid_assertions(saml_provider, signing_material, changes):
    response = signed_response(saml_provider, signing_material, "_request", **changes)
    with pytest.raises(SsoError):
        saml.verify(saml_provider, response, "_request")


def test_saml_rejects_rebound_and_tampered_response(saml_provider, signing_material):
    response = signed_response(saml_provider, signing_material, "_request")
    with pytest.raises(SsoError):
        saml.verify(saml_provider, response, "_different")
    raw = base64.b64decode(response).replace(b"person@example.test", b"attacker@example.test")
    with pytest.raises(SsoError):
        saml.verify(saml_provider, base64.b64encode(raw).decode(), "_request")


def test_saml_http_cookie_replay_and_domain_boundaries(http, saml_provider, signing_material):
    client, db, data = http
    provider_id = db.execute(
        "insert into identity_provider(org_id,protocol,name,is_active,entity_id,sso_url,x509_cert,"
        "jit_provisioning) values(%s,'saml','SAML test',true,%s,%s,%s,true) returning id",
        (data["org"], saml_provider.entity_id, saml_provider.sso_url, saml_provider.x509_cert),
    ).fetchone()["id"]
    db.execute(
        "insert into sso_domain(org_id,identity_provider_id,domain,verified_at)"
        " values(%s,%s,%s,now())",
        (data["org"], provider_id, data["slug"] + ".test"),
    )
    provider = replace(saml_provider, provider_id=provider_id, org_id=data["org"])

    def begin(email):
        result = client.get(
            f"/api/auth/sso/start?provider_id={provider_id}&redirect_to=/jobs",
            follow_redirects=False,
        )
        assert result.status_code == 303, result.text
        assert "SameSite=none" in result.headers["set-cookie"]
        state = parse_qs(urlsplit(result.headers["location"]).query)["RelayState"][0]
        nonce = db.execute(
            "select nonce from sso_login_request where state=%s", (state,)
        ).fetchone()["nonce"]
        return {
            "RelayState": state,
            "SAMLResponse": signed_response(provider, signing_material, nonce, email=email),
        }

    form = begin("new@" + data["slug"] + ".test")
    cookie = client.cookies.get("ats_saml_state")
    client.cookies.clear()
    assert client.post("/api/auth/sso/saml/callback", data=form).status_code == 401
    client.cookies.set("ats_saml_state", cookie)
    result = client.post("/api/auth/sso/saml/callback", data=form, follow_redirects=False)
    assert result.status_code == 303, result.text
    assert result.headers["location"] == "/jobs"
    assert client.get("/api/auth/me").status_code == 200
    client.cookies.set("ats_saml_state", cookie)
    assert client.post("/api/auth/sso/saml/callback", data=form).status_code == 401
    outside = begin("outsider@different.test")
    assert client.post("/api/auth/sso/saml/callback", data=outside).status_code == 401
    assert (
        db.execute(
            "select consumed_at from sso_login_request where state=%s", (outside["RelayState"],)
        ).fetchone()["consumed_at"]
        is not None
    )
