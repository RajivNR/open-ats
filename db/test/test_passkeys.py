"""Passkeys: adding one, signing in with it, and what is refused (0119).

A software authenticator stands in for the device: a real P-256 key pair whose
answers py_webauthn checks exactly as it would a phone's or a security key's.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import struct

import cbor2
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from test_http import PASSWORD, add_member, login
from test_http import http as http

from ats.core import passkeys


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class Authenticator:
    """One passkey on one device."""

    def __init__(self, rp_id: str, origin: str, user_verified: bool = True) -> None:
        self.rp_id, self.origin = rp_id, origin
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.credential_id = os.urandom(32)
        self.count = 0
        self.flags = 0x05 if user_verified else 0x01  # user present, and verified

    def _client_data(self, kind: str, challenge: str, origin: str | None = None) -> bytes:
        return json.dumps({
            "type": kind, "challenge": challenge, "origin": origin or self.origin,
            "crossOrigin": False,
        }).encode()

    def create(self, options: dict, origin: str | None = None) -> dict:
        numbers = self.key.public_key().public_numbers()
        cose = cbor2.dumps({1: 2, 3: -7, -1: 1, -2: numbers.x.to_bytes(32, "big"),
                            -3: numbers.y.to_bytes(32, "big")})
        auth_data = (
            hashlib.sha256(self.rp_id.encode()).digest()
            + bytes([self.flags | 0x40])  # attested credential data included
            + struct.pack(">I", self.count)
            + bytes(16)  # AAGUID
            + struct.pack(">H", len(self.credential_id)) + self.credential_id + cose
        )
        attestation = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth_data})
        return {
            "id": b64(self.credential_id), "rawId": b64(self.credential_id), "type": "public-key",
            "response": {
                "clientDataJSON": b64(
                    self._client_data("webauthn.create", options["challenge"], origin)
                ),
                "attestationObject": b64(attestation),
                "transports": ["internal", "hybrid"],
            },
            "clientExtensionResults": {},
        }

    def get(self, options: dict, count_up: bool = True) -> dict:
        if count_up:
            self.count += 1
        auth_data = (
            hashlib.sha256(self.rp_id.encode()).digest() + bytes([self.flags])
            + struct.pack(">I", self.count)
        )
        client_data = self._client_data("webauthn.get", options["challenge"])
        signature = self.key.sign(
            auth_data + hashlib.sha256(client_data).digest(), ec.ECDSA(hashes.SHA256())
        )
        return {
            "id": b64(self.credential_id), "rawId": b64(self.credential_id), "type": "public-key",
            "response": {
                "clientDataJSON": b64(client_data), "authenticatorData": b64(auth_data),
                "signature": b64(signature), "userHandle": None,
            },
            "clientExtensionResults": {},
        }


@pytest.fixture
def device(http):
    client, db, data = http
    rp = passkeys.relying_party("https://testserver/")
    return client, db, data, Authenticator(rp.id, rp.origin)


def add_passkey(client, device, name="MacBook"):
    started = client.post("/api/auth/passkeys/options", json={"password": PASSWORD})
    assert started.status_code == 200, started.text
    ceremony = started.json()
    options = ceremony["options"]
    assert options["authenticatorSelection"]["residentKey"] == "required"
    assert options["authenticatorSelection"]["userVerification"] == "required"
    return client.post("/api/auth/passkeys", json={
        "challenge_id": ceremony["challenge_id"], "name": name,
        "credential": device.create(options),
    })


def sign_in(client, device, **extra):
    client.cookies.clear()
    ceremony = client.post("/api/auth/login/passkey/options").json()
    return client.post("/api/auth/login/passkey", json={
        "challenge_id": ceremony["challenge_id"], "credential": device.get(ceremony["options"]),
        **extra,
    })


def test_a_passkey_is_added_with_the_password_and_signs_in_without_it(device):
    client, db, data, key = device
    login(client, data)
    wrong = client.post("/api/auth/passkeys/options", json={"password": "not it"})
    assert wrong.status_code == 401

    added = add_passkey(client, key)
    assert added.status_code == 201, added.text
    assert added.json()["name"] == "MacBook" and added.json()["last_used_at"] is None
    assert db.execute(
        "select count(*) as n from audit_log where action = 'passkey_added' and actor_user_id = %s",
        (data["user"],),
    ).fetchone()["n"] == 1

    signed = sign_in(client, key)
    assert signed.status_code == 200, signed.text
    assert signed.json()["user_id"] == str(data["user"])
    assert client.get("/api/auth/me").status_code == 200
    [row] = client.get("/api/auth/passkeys").json()
    assert row["last_used_at"] is not None


def test_a_passkey_counts_as_two_factors(device):
    client, db, data, key = device
    login(client, data)
    assert add_passkey(client, key).status_code == 201
    db.execute("update organization set require_two_factor = true where id = %s", (data["org"],))
    # A password alone is now asked for a second factor; a passkey is not.
    client.cookies.clear()
    password = client.post("/api/auth/login", json={"email": data["email"], "password": PASSWORD})
    assert password.status_code == 401
    assert sign_in(client, key).status_code == 200


def test_replays_strangers_clones_and_unverified_devices_are_refused(device):
    client, db, data, key = device
    login(client, data)
    assert add_passkey(client, key).status_code == 201

    client.cookies.clear()
    ceremony = client.post("/api/auth/login/passkey/options").json()
    answer = key.get(ceremony["options"])
    body = {"challenge_id": ceremony["challenge_id"], "credential": answer}
    assert client.post("/api/auth/login/passkey", json=body).status_code == 200
    client.cookies.clear()
    replay = client.post("/api/auth/login/passkey", json=body)
    assert replay.status_code == 401 and "expired" in replay.json()["detail"]

    stranger = Authenticator(key.rp_id, key.origin)
    assert sign_in(client, stranger).status_code == 401

    # A clone whose counter went backwards.
    key.count = 0
    cloned = sign_in(client, key)
    assert cloned.status_code == 401

    # A device that did not check the person (no fingerprint, face or PIN).
    login(client, data)
    lazy = Authenticator(key.rp_id, key.origin, user_verified=False)
    assert add_passkey(client, lazy, name="Lazy").status_code == 400


def test_a_passkey_for_another_site_is_refused(device):
    client, db, data, key = device
    login(client, data)
    started = client.post("/api/auth/passkeys/options", json={"password": PASSWORD}).json()
    phished = client.post("/api/auth/passkeys", json={
        "challenge_id": started["challenge_id"], "name": "Phished",
        "credential": key.create(started["options"], origin="https://ats-login.example.net"),
    })
    assert phished.status_code == 400
    assert client.get("/api/auth/passkeys").json() == []


def test_passkeys_are_renamed_and_removed_only_by_their_owner(device):
    client, db, data, key = device
    login(client, data)
    passkey = add_passkey(client, key).json()
    renamed = client.patch(f"/api/auth/passkeys/{passkey['id']}", json={"name": "Work phone"})
    assert renamed.status_code == 200 and renamed.json()["name"] == "Work phone"

    add_member(db, data["org"], "recruiter", "other@passkeys.test")
    client.cookies.clear()
    client.post("/api/auth/login", json={"email": "other@passkeys.test", "password": PASSWORD})
    assert client.get("/api/auth/passkeys").json() == []
    assert client.delete(f"/api/auth/passkeys/{passkey['id']}").status_code == 404

    login(client, data)
    assert client.delete(f"/api/auth/passkeys/{passkey['id']}").status_code == 204
    assert sign_in(client, key).status_code == 401
