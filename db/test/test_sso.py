"""Tests for OpenID Connect single sign-on.

No identity provider is contacted. A key pair is generated in the test, tokens
are signed with it, and the JWKS is served from memory, so every verification
check can be exercised including the ones that should fail.

    DATABASE_URL=postgres://postgres:...@localhost:5432/postgres pytest db/test
"""

from __future__ import annotations

import asyncio
import datetime as dt
import uuid

import pytest
from joserfc import jwt
from joserfc.jwk import KeySet, RSAKey

from ats.core import sso
from ats.core.sso import Assertion, Provider, SsoError

ISSUER = "https://idp.example.com"
CLIENT_ID = "ats-client-id"
NONCE = "the-nonce-we-generated"

_key = RSAKey.generate_key(2048, parameters={"kid": "test-key-1"})
_keyset = KeySet([_key])


def run(coro):
    return asyncio.run(coro)


class _SyncConn:
    def __init__(self, conn):
        self._conn = conn

    async def execute(self, sql, params=None):
        cur = self._conn.execute(sql, params)

        class _Result:
            async def fetchone(inner):
                return cur.fetchone()

            async def fetchall(inner):
                return cur.fetchall()

        return _Result()


def make_token(**overrides) -> str:
    now = int(dt.datetime.now(dt.UTC).timestamp())
    claims = {
        "iss": ISSUER,
        "sub": "idp-subject-0001",
        "aud": CLIENT_ID,
        "exp": now + 300,
        "iat": now,
        "nonce": NONCE,
        "email": "person@corp.example",
        "email_verified": True,
        "name": "A Person",
    }
    claims.update(overrides)
    for key in [k for k, v in claims.items() if v is _OMIT]:
        del claims[key]
    return jwt.encode({"alg": "RS256", "kid": "test-key-1"}, claims, _key)


class _Omit:
    pass


_OMIT = _Omit()


def a_provider(**overrides) -> Provider:
    defaults = {
        "provider_id": uuid.uuid4(),
        "org_id": uuid.uuid4(),
        "org_slug": "corp",
        "protocol": "oidc",
        "issuer": ISSUER,
        "client_id": CLIENT_ID,
        "client_secret": "shh",
        "scopes": "openid email profile",
        "claim_email": "email",
        "claim_name": "name",
        "jit_provisioning": False,
    }
    defaults.update(overrides)
    return Provider(**defaults)


@pytest.fixture
def document(monkeypatch):
    """Discovery and JWKS served from memory."""
    doc = {
        "issuer": ISSUER,
        "authorization_endpoint": f"{ISSUER}/authorize",
        "token_endpoint": f"{ISSUER}/token",
        "jwks_uri": f"{ISSUER}/jwks",
    }
    sso.clear_caches()

    async def fake_keys(jwks_uri):
        return _keyset

    monkeypatch.setattr(sso, "signing_keys", fake_keys)
    yield doc
    sso.clear_caches()


def verify(token, provider=None, nonce=NONCE, doc=None):
    return run(sso.verify_id_token(provider or a_provider(), doc, token, nonce))


# ---------------------------------------------------------------------------
# Token verification: the part that must not be wrong
# ---------------------------------------------------------------------------


def test_a_valid_token_is_accepted(document):
    result = verify(make_token(), doc=document)
    assert isinstance(result, Assertion)
    assert result.subject == "idp-subject-0001"
    assert result.email == "person@corp.example"
    assert result.full_name == "A Person"


def test_a_token_from_another_issuer_is_refused(document):
    with pytest.raises(SsoError, match="wrong issuer"):
        verify(make_token(iss="https://evil.example.com"), doc=document)


def test_a_token_for_another_application_is_refused(document):
    """Same provider, different client. A very common real misconfiguration."""
    with pytest.raises(SsoError, match="not issued for this application"):
        verify(make_token(aud="some-other-app"), doc=document)


def test_a_multi_audience_token_with_a_foreign_azp_is_refused(document):
    with pytest.raises(SsoError, match="not issued for this application"):
        verify(make_token(aud=[CLIENT_ID, "other"], azp="other"), doc=document)


def test_a_multi_audience_token_with_our_azp_is_accepted(document):
    result = verify(make_token(aud=[CLIENT_ID, "other"], azp=CLIENT_ID), doc=document)
    assert result.subject == "idp-subject-0001"


def test_a_replayed_token_with_the_wrong_nonce_is_refused(document):
    with pytest.raises(SsoError, match="does not match this sign-in request"):
        verify(make_token(nonce="a-different-nonce"), doc=document)


def test_an_expired_token_is_refused(document):
    now = int(dt.datetime.now(dt.UTC).timestamp())
    with pytest.raises(SsoError, match="expired"):
        verify(make_token(exp=now - 3600), doc=document)


def test_a_token_issued_in_the_future_is_refused(document):
    now = int(dt.datetime.now(dt.UTC).timestamp())
    with pytest.raises(SsoError, match="not valid yet"):
        verify(make_token(iat=now + 3600), doc=document)


def test_a_token_signed_by_the_wrong_key_is_refused(document):
    other = RSAKey.generate_key(2048, parameters={"kid": "test-key-1"})
    now = int(dt.datetime.now(dt.UTC).timestamp())
    forged = jwt.encode(
        {"alg": "RS256", "kid": "test-key-1"},
        {
            "iss": ISSUER,
            "sub": "attacker",
            "aud": CLIENT_ID,
            "exp": now + 300,
            "nonce": NONCE,
            "email": "attacker@corp.example",
        },
        other,
    )
    with pytest.raises(SsoError, match="signature is not valid"):
        verify(forged, doc=document)


def test_a_token_with_no_subject_is_refused(document):
    with pytest.raises(SsoError, match="no subject"):
        verify(make_token(sub=_OMIT), doc=document)


def test_a_token_with_no_email_is_refused(document):
    with pytest.raises(SsoError, match="no 'email' claim"):
        verify(make_token(email=_OMIT), doc=document)


def test_an_unverified_email_is_refused(document):
    """Some providers let a user set any address until it is confirmed."""
    with pytest.raises(SsoError, match="not verified"):
        verify(make_token(email_verified=False), doc=document)


def test_a_custom_email_claim_is_honoured(document):
    provider = a_provider(claim_email="upn")
    result = verify(
        make_token(email=_OMIT, upn="person@corp.example"), provider=provider, doc=document
    )
    assert result.email == "person@corp.example"


def test_the_email_is_normalised(document):
    result = verify(make_token(email="  Person@Corp.Example  "), doc=document)
    assert result.email == "person@corp.example"


def test_only_asymmetric_algorithms_are_accepted():
    """Guards against algorithm confusion, where the attacker picks the algorithm."""
    assert "none" not in sso.SIGNING_ALGORITHMS
    assert not any(alg.startswith("HS") for alg in sso.SIGNING_ALGORITHMS)


@pytest.mark.parametrize(
    "claims",
    [
        {"iss": ISSUER + "/"},
        {"aud": [CLIENT_ID, "other"]},
        {"aud": [CLIENT_ID, 7]},
        {"azp": "other"},
        {"exp": "tomorrow"},
        {"exp": True},
        {"exp": _OMIT},
        {"iat": _OMIT},
        {"iat": "yesterday"},
        {"nbf": 9999999999},
        {"sub": 123},
        {"email": ["someone@corp.example"]},
        {"email_verified": _OMIT},
        {"email_verified": "true"},
    ],
)
def test_malformed_or_incomplete_identity_claims_are_refused(document, claims):
    with pytest.raises(SsoError):
        verify(make_token(**claims), doc=document)


def test_a_provider_cannot_link_an_account_from_another_domain(conn, provider_row):
    provider = run(sso.provider_for_email(_SyncConn(conn), "x@corp.example"))
    with pytest.raises(SsoError, match="cannot sign in"):
        run(sso.provision(_SyncConn(conn), provider, _assertion(email="rec@acme.test")))


def test_sso_cannot_create_membership_for_an_existing_global_account(conn, provider_row):
    conn.execute("update identity_provider set jit_provisioning=true")
    conn.execute("insert into app_user(email,full_name) values('outsider@corp.example','Outside')")
    provider = run(sso.provider_for_email(_SyncConn(conn), "x@corp.example"))
    with pytest.raises(SsoError, match="cannot sign in"):
        run(sso.provision(_SyncConn(conn), provider, _assertion(email="outsider@corp.example")))


def test_sso_does_not_restore_a_removed_membership(conn, provider_row):
    conn.execute("update identity_provider set jit_provisioning=true")
    provider = run(sso.provider_for_email(_SyncConn(conn), "x@corp.example"))
    user_id = run(sso.provision(_SyncConn(conn), provider, _assertion()))
    conn.execute("delete from membership where user_id=%s", (user_id,))
    with pytest.raises(SsoError, match="cannot sign in"):
        run(sso.provision(_SyncConn(conn), provider, _assertion(email="renamed@corp.example")))


# ---------------------------------------------------------------------------
# Login request state
# ---------------------------------------------------------------------------


@pytest.fixture
def provider_row(conn, org):
    row = conn.execute(
        """
        insert into identity_provider (org_id, protocol, name, is_active, issuer,
                                       client_id, client_secret)
        values (%s,'oidc','Corp IdP',true,%s,%s,'shh') returning id
        """,
        (org["org"], ISSUER, CLIENT_ID),
    ).fetchone()
    conn.execute(
        """
        insert into sso_domain (org_id, identity_provider_id, domain, verified_at)
        values (%s,%s,'corp.example', now())
        """,
        (org["org"], row["id"]),
    )
    return {"provider": row["id"], **org}


def _pending(conn, provider_id, state="state-1", minutes=10):
    conn.execute(
        """
        insert into sso_login_request (identity_provider_id, state, nonce, code_verifier,
                                       expires_at)
        values (%s,%s,%s,%s, now() + make_interval(mins => %s))
        """,
        (provider_id, state, NONCE, "verifier", minutes),
    )


def test_a_login_request_can_only_be_consumed_once(conn, provider_row):
    _pending(conn, provider_row["provider"])
    first = run(sso.consume_request(_SyncConn(conn), "state-1"))
    assert first["nonce"] == NONCE
    with pytest.raises(SsoError, match="already used"):
        run(sso.consume_request(_SyncConn(conn), "state-1"))


def test_an_unknown_state_is_refused(conn, provider_row):
    with pytest.raises(SsoError):
        run(sso.consume_request(_SyncConn(conn), "never-issued"))


def test_an_expired_login_request_is_refused(conn, provider_row):
    _pending(conn, provider_row["provider"], state="old", minutes=-1)
    with pytest.raises(SsoError):
        run(sso.consume_request(_SyncConn(conn), "old"))


# ---------------------------------------------------------------------------
# Domain routing
# ---------------------------------------------------------------------------


def test_a_verified_domain_routes_to_its_provider(conn, provider_row):
    provider = run(sso.provider_for_email(_SyncConn(conn), "someone@corp.example"))
    assert provider.provider_id == provider_row["provider"]
    assert provider.issuer == ISSUER


def test_an_unverified_domain_does_not_route(conn, provider_row):
    """Otherwise anyone could claim a domain and capture its sign-ins."""
    conn.execute("update sso_domain set verified_at = null")
    with pytest.raises(sso.NoProviderConfigured):
        run(sso.provider_for_email(_SyncConn(conn), "someone@corp.example"))


def test_an_inactive_provider_does_not_route(conn, provider_row):
    conn.execute("update identity_provider set is_active = false")
    with pytest.raises(sso.NoProviderConfigured):
        run(sso.provider_for_email(_SyncConn(conn), "someone@corp.example"))


def test_an_unknown_domain_does_not_route(conn, provider_row):
    with pytest.raises(sso.NoProviderConfigured):
        run(sso.provider_for_email(_SyncConn(conn), "someone@elsewhere.example"))


def test_two_organizations_cannot_claim_the_same_domain(conn, provider_row):
    import psycopg

    other = conn.execute(
        "insert into organization (name, slug) values ('Other','other2') returning id"
    ).fetchone()
    provider = conn.execute(
        """
        insert into identity_provider (org_id, protocol, name, is_active, issuer,
                                       client_id, client_secret)
        values (%s,'oidc','Other IdP',true,%s,%s,'shh') returning id
        """,
        (other["id"], ISSUER, "other-client"),
    ).fetchone()
    with pytest.raises(psycopg.errors.UniqueViolation):
        with conn.transaction():
            conn.execute(
                "insert into sso_domain (org_id, identity_provider_id, domain, verified_at)"
                " values (%s,%s,'corp.example', now())",
                (other["id"], provider["id"]),
            )


# ---------------------------------------------------------------------------
# Provisioning
# ---------------------------------------------------------------------------


def _assertion(email="newcomer@corp.example", subject="idp-subject-0001"):
    return Assertion(subject=subject, email=email, full_name="A Person")


def test_provisioning_is_refused_when_the_provider_may_not_create_accounts(conn, provider_row):
    provider = run(sso.provider_for_email(_SyncConn(conn), "x@corp.example"))
    with pytest.raises(SsoError, match="not allowed to create"):
        run(sso.provision(_SyncConn(conn), provider, _assertion()))


def test_provisioning_creates_a_user_when_allowed(conn, provider_row):
    conn.execute("update identity_provider set jit_provisioning = true")
    provider = run(sso.provider_for_email(_SyncConn(conn), "x@corp.example"))
    user_id = run(sso.provision(_SyncConn(conn), provider, _assertion()))

    row = conn.execute("select email, full_name from app_user where id = %s", (user_id,)).fetchone()
    assert row["email"] == "newcomer@corp.example"

    member = conn.execute(
        "select role from membership where user_id = %s and org_id = %s",
        (user_id, provider_row["org"]),
    ).fetchone()
    assert member["role"] == "interviewer", "should use the provider's default role"


def test_an_existing_account_is_linked_rather_than_duplicated(conn, provider_row):
    """Turning on single sign-on must not orphan people who already had logins."""
    provider = run(sso.provider_for_email(_SyncConn(conn), "x@corp.example"))
    existing = provider_row["user"]
    conn.execute("update app_user set email='member@corp.example' where id=%s", (existing,))
    email = conn.execute("select email from app_user where id = %s", (existing,)).fetchone()[
        "email"
    ]

    user_id = run(sso.provision(_SyncConn(conn), provider, _assertion(email=str(email))))
    assert user_id == existing, "a second account was created for the same person"

    credential = conn.execute(
        "select kind, provider_subject from user_credential where user_id = %s", (existing,)
    ).fetchone()
    assert credential["kind"] == "oidc"
    assert credential["provider_subject"] == "idp-subject-0001"


def test_the_same_subject_returns_the_same_user(conn, provider_row):
    conn.execute("update identity_provider set jit_provisioning = true")
    provider = run(sso.provider_for_email(_SyncConn(conn), "x@corp.example"))
    first = run(sso.provision(_SyncConn(conn), provider, _assertion()))
    second = run(sso.provision(_SyncConn(conn), provider, _assertion()))
    assert first == second

    count = conn.execute(
        "select count(*) n from app_user where email = 'newcomer@corp.example'"
    ).fetchone()
    assert count["n"] == 1


def test_a_changed_email_still_resolves_by_subject(conn, provider_row):
    """People change their name at work; the subject is the stable identifier."""
    conn.execute("update identity_provider set jit_provisioning = true")
    provider = run(sso.provider_for_email(_SyncConn(conn), "x@corp.example"))
    first = run(sso.provision(_SyncConn(conn), provider, _assertion()))
    second = run(sso.provision(_SyncConn(conn), provider, _assertion(email="renamed@corp.example")))
    assert first == second


# ---------------------------------------------------------------------------
# Configuration guards
# ---------------------------------------------------------------------------


def test_an_oidc_provider_needs_exactly_one_secret_source(conn, org):
    import psycopg

    for secret, env in ((None, None), ("shh", "ATS_SECRET")):
        with pytest.raises(psycopg.errors.CheckViolation):
            with conn.transaction():
                conn.execute(
                    """
                    insert into identity_provider (org_id, protocol, name, issuer,
                                                   client_id, client_secret, client_secret_env)
                    values (%s,'oidc','Bad',%s,'cid',%s,%s)
                    """,
                    (org["org"], ISSUER, secret, env),
                )


def test_a_secret_named_in_the_environment_is_preferred(conn, provider_row, monkeypatch):
    monkeypatch.setenv("ATS_TEST_IDP_SECRET", "from-the-environment")
    conn.execute(
        "update identity_provider set client_secret = null,"
        " client_secret_env = 'ATS_TEST_IDP_SECRET'"
    )
    provider = run(sso.provider_for_email(_SyncConn(conn), "x@corp.example"))
    assert provider.client_secret == "from-the-environment"


def test_a_missing_environment_secret_is_an_error_not_a_blank(conn, provider_row):
    conn.execute(
        "update identity_provider set client_secret = null,"
        " client_secret_env = 'ATS_DEFINITELY_NOT_SET'"
    )
    with pytest.raises(SsoError, match="is not set"):
        run(sso.provider_for_email(_SyncConn(conn), "x@corp.example"))


# ---------------------------------------------------------------------------
# Sign-in buttons
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("issuer", "sso_url", "expected"),
    [
        ("https://accounts.google.com", None, "google"),
        ("https://login.microsoftonline.com/0000-tenant/v2.0", None, "microsoft"),
        ("https://sts.windows.net/0000-tenant/", None, "microsoft"),
        (None, "https://accounts.google.com/o/saml2/idp?idpid=abc", "google"),
        (None, "https://login.microsoftonline.com/0000-tenant/saml2", "microsoft"),
        ("https://corp.okta.com", None, None),
        # A look-alike host is not the real thing.
        ("https://accounts.google.com.example.net", None, None),
        ("https://example.net/accounts.google.com", None, None),
        ("", "", None),
    ],
)
def test_a_provider_is_recognised_by_the_host_it_was_registered_with(issuer, sso_url, expected):
    assert sso.brand(issuer, sso_url) == expected


def test_a_single_organization_offers_its_provider_up_front(conn, provider_row):
    conn.execute(
        "update identity_provider set issuer = 'https://accounts.google.com', name = 'Google'"
    )
    options = run(sso.sign_in_options(_SyncConn(conn)))
    assert [(o.provider_id, o.name, o.brand) for o in options] == [
        (provider_row["provider"], "Google", "google")
    ]


def test_a_shared_install_names_no_provider_up_front(conn, provider_row):
    """Otherwise the sign-in page would tell a stranger who the tenants are."""
    conn.execute("insert into organization (name, slug) values ('Other', 'other')")
    assert run(sso.sign_in_options(_SyncConn(conn))) == []


def test_a_provider_without_a_verified_domain_is_not_offered(conn, provider_row):
    conn.execute("update sso_domain set verified_at = null")
    assert run(sso.sign_in_options(_SyncConn(conn))) == []


def test_a_provider_that_is_switched_off_is_not_offered(conn, provider_row):
    conn.execute("update identity_provider set is_active = false")
    assert run(sso.sign_in_options(_SyncConn(conn))) == []
