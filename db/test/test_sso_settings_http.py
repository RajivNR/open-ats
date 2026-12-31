"""Single sign-on settings: write-only secrets, verified domains, and safe defaults."""

from __future__ import annotations

from test_http import PASSWORD, add_member, login
from test_http import http as http

from ats.api.routers import sso_settings

OIDC = {
    "name": "Company Entra",
    "protocol": "oidc",
    "issuer": "https://login.example.test/tenant/v2.0",
    "client_id": "ats-client",
    "client_secret": "s3cret-value-never-shown",
}


def _provider(body):
    [provider] = body["providers"]
    return provider


def test_a_provider_is_set_up_verified_and_switched_on(http, monkeypatch):
    client, db, data = http
    login(client, data)
    created = client.post("/api/settings/sso/providers", json=OIDC)
    assert created.status_code == 201, created.text
    # The secret is saved but never sent back.
    assert "s3cret-value-never-shown" not in created.text
    provider = _provider(created.json())
    assert provider["secret_saved"] is True and provider["is_active"] is False
    assert created.json()["oidc_redirect_uri"].endswith("/api/auth/sso/callback")

    # Editing without a secret keeps the saved one.
    edited = client.put(
        f"/api/settings/sso/providers/{provider['id']}",
        json={**OIDC, "client_secret": None, "claim_email": "upn"},
    )
    assert edited.status_code == 200, edited.text
    assert _provider(edited.json())["secret_saved"] is True
    assert _provider(edited.json())["claim_email"] == "upn"

    # No verified domain yet, so it cannot be switched on.
    refused = client.put(
        f"/api/settings/sso/providers/{provider['id']}/active", json={"is_active": True}
    )
    assert refused.status_code == 422

    added = client.post(
        f"/api/settings/sso/providers/{provider['id']}/domains", json={"domain": "@Acme-SSO.test"}
    )
    assert added.status_code == 201, added.text
    [domain] = _provider(added.json())["domains"]
    assert domain["domain"] == "acme-sso.test" and domain["verified_at"] is None
    assert domain["record_name"] == "_ats-verification.acme-sso.test"

    async def no_record(name):
        return []

    monkeypatch.setattr(sso_settings, "lookup_txt", no_record)
    not_yet = client.post(f"/api/settings/sso/domains/{domain['id']}/verify")
    assert not_yet.status_code == 422 and "_ats-verification.acme-sso.test" in not_yet.text

    async def the_record(name):
        assert name == domain["record_name"]
        return ["something-else", domain["record_value"]]

    monkeypatch.setattr(sso_settings, "lookup_txt", the_record)
    verified = client.post(f"/api/settings/sso/domains/{domain['id']}/verify")
    assert verified.status_code == 200
    assert _provider(verified.json())["domains"][0]["verified_at"] is not None

    switched = client.put(
        f"/api/settings/sso/providers/{provider['id']}/active", json={"is_active": True}
    )
    assert switched.status_code == 200 and _provider(switched.json())["is_active"] is True

    # Sign-in now routes people from that domain to the provider.
    discovery = client.post("/api/auth/sso/discover", json={"email": "sam@acme-sso.test"})
    assert discovery.json()["single_sign_on"] is True

    # The only verified domain of a live provider cannot be removed.
    assert client.delete(f"/api/settings/sso/domains/{domain['id']}").status_code == 409

    # Every change is audited by field name, never by value.
    audited = db.execute(
        "select after::text as after from audit_log where org_id=%s"
        " and entity_type='identity_provider'",
        (data["org"],),
    ).fetchall()
    assert audited and all("s3cret-value-never-shown" not in row["after"] for row in audited)
    assert any("client_secret" in row["after"] for row in audited)


def test_unsafe_settings_are_refused(http):
    client, db, data = http
    login(client, data)
    url = "/api/settings/sso/providers"
    assert client.post(url, json={**OIDC, "default_role": "admin"}).status_code == 422
    assert client.post(url, json={**OIDC, "issuer": "http://insecure.test"}).status_code == 422
    both = client.post(url, json={**OIDC, "client_secret_env": "SSO_SECRET"})
    assert both.status_code == 422
    no_secret = client.post(url, json={**OIDC, "client_secret": None})
    assert no_secret.status_code == 422
    saml = client.post(url, json={"name": "Okta", "protocol": "saml", "entity_id": "x"})
    assert saml.status_code == 422

    # A secret kept in the environment is named, never stored.
    env = client.post(
        url, json={**OIDC, "name": "From env", "client_secret": None, "client_secret_env": "SSO_X"}
    )
    assert env.status_code == 201, env.text
    [provider] = env.json()["providers"]
    assert provider["secret_saved"] is False and provider["client_secret_env"] == "SSO_X"

    # A domain another organization uses cannot be claimed.
    other = db.execute(
        "insert into organization(name,slug) values('Other','other-sso-org') returning id"
    ).fetchone()["id"]
    other_provider = db.execute(
        "insert into identity_provider(org_id,name,issuer,client_id,client_secret)"
        " values(%s,'Theirs','https://idp.other.test','c','s') returning id",
        (other,),
    ).fetchone()["id"]
    db.execute(
        "insert into sso_domain(org_id,identity_provider_id,domain) values(%s,%s,'taken.test')",
        (other, other_provider),
    )
    claimed = client.post(
        f"/api/settings/sso/providers/{provider['id']}/domains", json={"domain": "taken.test"}
    )
    assert claimed.status_code == 409
    bad = client.post(
        f"/api/settings/sso/providers/{provider['id']}/domains", json={"domain": "not a domain"}
    )
    assert bad.status_code == 422


def test_only_owners_and_administrators_manage_sign_on(http):
    client, db, data = http
    add_member(db, data["org"], "recruiter", "reza.sso@example.test")
    client.post(
        "/api/auth/login", json={"email": "reza.sso@example.test", "password": PASSWORD}
    )
    assert client.get("/api/settings/sso").status_code == 403
    assert client.post("/api/settings/sso/providers", json=OIDC).status_code == 403


def test_sign_in_names_google_and_microsoft_and_nothing_secret(http):
    client, db, data = http
    provider = db.execute(
        "insert into identity_provider(org_id,name,is_active,issuer,client_id,client_secret)"
        " values(%s,'Entra',true,'https://login.microsoftonline.com/tenant/v2.0','c','hush')"
        " returning id",
        (data["org"],),
    ).fetchone()["id"]
    db.execute(
        "insert into sso_domain(org_id,identity_provider_id,domain,verified_at)"
        " values(%s,%s,'entra-brand.test',now())",
        (data["org"], provider),
    )

    # Typing an address on that domain says which provider it is.
    discovery = client.post("/api/auth/sso/discover", json={"email": "sam@entra-brand.test"})
    assert discovery.json()["brand"] == "microsoft"
    assert discovery.json()["start_url"].endswith(f"provider_id={provider}")

    # Before an address is typed, a provider is named only when this install
    # has a single organization.
    options = client.get("/api/auth/sso/options")
    assert options.status_code == 200, options.text
    alone = db.execute("select count(*) = 1 as alone from organization").fetchone()["alone"]
    offered = options.json()["providers"]
    assert ("Entra" in [option["name"] for option in offered]) is alone
    assert all(set(option) == {"name", "brand", "start_url"} for option in offered)
    assert "hush" not in options.text
