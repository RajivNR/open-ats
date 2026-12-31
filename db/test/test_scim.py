"""SCIM 2.0 provisioning, with requests shaped the way Okta and Microsoft Entra ID send them."""

from __future__ import annotations

import pytest
from test_http import PASSWORD, add_member, login
from test_http import http as http

SCIM = "/api/scim/v2"


@pytest.fixture
def scim(http):
    client, db, data = http
    login(client, data)
    issued = client.post("/api/integrations/scim/token", json={"default_role": "recruiter"})
    assert issued.status_code == 201, issued.text
    token = issued.json()["secret"]
    assert token.startswith("scim_") and token.startswith(issued.json()["token"]["prefix"])
    return client, db, data, {"Authorization": f"Bearer {token}"}


def okta_user(email="grace@acme.test", **extra):
    return {
        "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
        "userName": email,
        "name": {"givenName": "Grace", "familyName": "Hopper"},
        "emails": [{"primary": True, "value": email, "type": "work"}],
        "active": True,
        "externalId": "00u1abcd",
        **extra,
    }


def test_the_token_is_shown_once_and_stored_only_as_a_hash(scim):
    client, db, data, headers = scim
    stored = db.execute(
        "select token_hash, prefix from scim_token where revoked_at is null"
    ).fetchone()
    assert headers["Authorization"].split()[1] not in stored["token_hash"]
    setup = client.get("/api/integrations/scim").json()
    assert "secret" not in setup and setup["base_url"].endswith("/api/scim/v2")
    assert setup["default_role"] == "recruiter"
    assert (
        client.get(f"{SCIM}/Users", headers={"Authorization": "Bearer scim_wrong"}).status_code
        == 401
    )
    missing = client.get(f"{SCIM}/Users")
    assert missing.status_code == 401
    assert missing.json()["schemas"] == ["urn:ietf:params:scim:api:messages:2.0:Error"]
    assert missing.headers["content-type"].startswith("application/scim+json")


def test_okta_adds_finds_and_updates_a_person(scim):
    client, db, data, headers = scim
    # Okta looks for the person first, then adds them.
    looked = client.get(
        f'{SCIM}/Users?filter=userName eq "grace@acme.test"&startIndex=1&count=100', headers=headers
    )
    assert looked.json()["totalResults"] == 0
    created = client.post(f"{SCIM}/Users", json=okta_user(), headers=headers)
    assert created.status_code == 201, created.text
    user = created.json()
    assert user["userName"] == "grace@acme.test" and user["active"] is True
    assert user["name"]["familyName"] == "Hopper" and user["externalId"] == "00u1abcd"
    member = db.execute(
        "select m.role::text, m.is_active from membership m where m.user_id=%s and m.org_id=%s",
        (user["id"], data["org"]),
    ).fetchone()
    assert member == {"role": "recruiter", "is_active": True}

    again = client.post(f"{SCIM}/Users", json=okta_user(), headers=headers)
    assert again.status_code == 409 and again.json()["scimType"] == "uniqueness"
    found = client.get(f'{SCIM}/Users?filter=externalId eq "00u1abcd"', headers=headers).json()
    assert [r["id"] for r in found["Resources"]] == [user["id"]]

    # Okta's PATCH: no path, a value object.
    renamed = client.patch(
        f"{SCIM}/Users/{user['id']}",
        json={
            "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
            "Operations": [{"op": "replace", "value": {"name.givenName": "Rear Admiral Grace"}}],
        },
        headers=headers,
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["displayName"] == "Rear Admiral Grace"
    replaced = client.put(
        f"{SCIM}/Users/{user['id']}",
        json=okta_user(name={"formatted": "Grace B. Hopper"}),
        headers=headers,
    )
    assert replaced.json()["displayName"] == "Grace B. Hopper"


def test_entra_switches_people_off_and_on_and_delete_only_deactivates(scim):
    client, db, data, headers = scim
    user = client.post(f"{SCIM}/Users", json=okta_user("lin@acme.test"), headers=headers).json()
    # Entra's PATCH: capitalised op, a path, and the value as a string.
    off = client.patch(
        f"{SCIM}/Users/{user['id']}",
        json={
            "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
            "Operations": [{"op": "Replace", "path": "active", "value": "False"}],
        },
        headers=headers,
    )
    assert off.status_code == 200 and off.json()["active"] is False
    assert (
        db.execute("select is_active from membership where user_id=%s", (user["id"],)).fetchone()[
            "is_active"
        ]
        is False
    )
    on = client.patch(
        f"{SCIM}/Users/{user['id']}",
        json={"Operations": [{"op": "replace", "value": {"active": True}}]},
        headers=headers,
    )
    assert on.json()["active"] is True
    assert client.delete(f"{SCIM}/Users/{user['id']}", headers=headers).status_code == 204
    kept = client.get(f"{SCIM}/Users/{user['id']}", headers=headers)
    assert kept.status_code == 200 and kept.json()["active"] is False


def test_the_last_owner_stays_and_api_keys_never_appear(scim):
    client, db, data, headers = scim
    db.execute("update membership set role='owner' where user_id=%s", (data["user"],))
    issued = client.post(
        "/api/integrations/api-keys", json={"name": "Reporting", "access": "read_only"}
    )
    assert issued.status_code == 201, issued.text
    listed = client.get(f"{SCIM}/Users", headers=headers).json()
    assert [r["userName"] for r in listed["Resources"]] == [data["email"]]
    refused = client.patch(
        f"{SCIM}/Users/{data['user']}",
        json={"Operations": [{"op": "replace", "path": "active", "value": False}]},
        headers=headers,
    )
    assert refused.status_code == 400 and "owner" in refused.json()["detail"]


def test_a_new_token_ends_the_old_one_and_only_administrators_manage_them(scim):
    client, db, data, headers = scim
    assert client.get(f"{SCIM}/Users", headers=headers).status_code == 200
    client.post("/api/integrations/scim/token", json={"default_role": "interviewer"})
    assert client.get(f"{SCIM}/Users", headers=headers).status_code == 401
    assert client.delete("/api/integrations/scim/token").json()["token"] is None

    add_member(db, data["org"], "recruiter", "rec@scim.test")
    client.post("/api/auth/login", json={"email": "rec@scim.test", "password": PASSWORD})
    assert client.get("/api/integrations/scim").status_code == 403
    assert client.post("/api/integrations/scim/token", json={}).status_code == 403


def test_service_provider_config_and_groups(scim):
    client, db, data, headers = scim
    config = client.get(f"{SCIM}/ServiceProviderConfig", headers=headers).json()
    assert config["patch"]["supported"] is True and config["bulk"]["supported"] is False
    assert client.get(f"{SCIM}/Groups", headers=headers).json()["totalResults"] == 0
    bad = client.get(f'{SCIM}/Users?filter=title sw "x"', headers=headers)
    assert bad.status_code == 400 and bad.json()["scimType"] == "invalidFilter"
