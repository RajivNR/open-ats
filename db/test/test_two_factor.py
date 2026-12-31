"""Two-factor sign-in: the code arithmetic, and every path through HTTP."""

from __future__ import annotations

import base64
import datetime as dt

import pytest
from cryptography.fernet import Fernet
from test_http import PASSWORD, add_member, login
from test_http import http as http

from ats.config import settings
from ats.core import two_factor

# RFC 6238 appendix B, SHA-1, secret "12345678901234567890". The RFC lists
# eight digits; authenticator apps use the last six.
RFC_SECRET = base64.b32encode(b"12345678901234567890").decode()
RFC_VECTORS = [
    (59, "287082"),
    (1111111109, "081804"),
    (1111111111, "050471"),
    (1234567890, "005924"),
    (2000000000, "279037"),
]


@pytest.mark.parametrize(("unix", "code"), RFC_VECTORS)
def test_codes_match_rfc_6238(unix, code):
    moment = dt.datetime.fromtimestamp(unix, dt.UTC)
    assert two_factor.code_for(RFC_SECRET, two_factor.step_at(moment)) == code
    assert two_factor.matching_step(RFC_SECRET, code, after=None, moment=moment) is not None


def test_a_code_is_accepted_one_step_either_side_and_only_after_the_last_used():
    moment = dt.datetime.fromtimestamp(1234567890, dt.UTC)
    step = two_factor.step_at(moment)
    for offset in (-1, 0, 1):
        code = two_factor.code_for(RFC_SECRET, step + offset)
        assert (
            two_factor.matching_step(RFC_SECRET, code, after=None, moment=moment) == step + offset
        )
    stale = two_factor.code_for(RFC_SECRET, step - 2)
    assert two_factor.matching_step(RFC_SECRET, stale, after=None, moment=moment) is None
    current = two_factor.code_for(RFC_SECRET, step)
    assert two_factor.matching_step(RFC_SECRET, current, after=step, moment=moment) is None
    assert two_factor.matching_step(RFC_SECRET, "12 34 5", after=None, moment=moment) is None


def test_recovery_codes_are_distinct_and_forgiving_to_type():
    codes = two_factor.new_recovery_codes()
    assert len(set(codes)) == two_factor.RECOVERY_CODE_COUNT
    code = codes[0]
    assert two_factor.recovery_code_hash(code) == two_factor.recovery_code_hash(
        " " + code.upper().replace("-", " ") + " "
    )


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------


class Clock:
    def __init__(self) -> None:
        self.now = dt.datetime(2030, 1, 1, 23, 0, 0, tzinfo=dt.UTC)

    def tick(self, steps: int = 1) -> None:
        self.now += dt.timedelta(seconds=two_factor.STEP_SECONDS * steps)


@pytest.fixture
def tf(http, monkeypatch):
    monkeypatch.setenv("TWO_FACTOR_SECRET_KEYS", Fernet.generate_key().decode())
    settings.cache_clear()
    clock = Clock()
    monkeypatch.setattr(two_factor, "_now", lambda: clock.now)
    client, db, data = http
    return client, db, data, clock


def code(secret: str, clock: Clock) -> str:
    return two_factor.code_for(secret, two_factor.step_at(clock.now))


def enable(client, clock: Clock) -> tuple[str, list[str]]:
    started = client.post("/api/auth/two-factor/setup", json={"password": PASSWORD})
    assert started.status_code == 200, started.text
    secret = started.json()["secret"]
    confirmed = client.post("/api/auth/two-factor/confirm", json={"code": code(secret, clock)})
    assert confirmed.status_code == 200, confirmed.text
    clock.tick()
    return secret, confirmed.json()["recovery_codes"]


def password_step(client, email: str):
    return client.post("/api/auth/login", json={"email": email, "password": PASSWORD})


def audit_actions(db, entity):
    rows = db.execute(
        "select action from audit_log where entity_id=%s order by occurred_at", (entity,)
    ).fetchall()
    return [r["action"] for r in rows]


def test_without_keys_two_factor_uses_a_key_of_its_own(http, monkeypatch, tmp_path):
    client, _, data = http
    # Empty rather than unset, so a developer's .env cannot supply them.
    monkeypatch.setenv("TWO_FACTOR_SECRET_KEYS", "")
    settings.cache_clear()
    login(client, data)
    status = client.get("/api/auth/two-factor").json()
    assert status["has_password"] is True
    assert status["available"] is True and status["unavailable_reason"] is None
    started = client.post("/api/auth/two-factor/setup", json={"password": PASSWORD})
    assert started.status_code == 200, started.text
    # The key is kept in SECRET_KEY_FILE, which the fixture points away from the checkout.
    assert (tmp_path / "secret.key").exists()


def test_setup_needs_the_password_and_a_correct_first_code(tf):
    client, db, data, clock = tf
    login(client, data)
    assert client.post("/api/auth/two-factor/setup", json={"password": "wrong"}).status_code == 401

    started = client.post("/api/auth/two-factor/setup", json={"password": PASSWORD}).json()
    assert started["otpauth_uri"].startswith("otpauth://totp/openATS:")
    assert f"secret={started['secret']}" in started["otpauth_uri"]
    assert started["qr_code"].startswith("data:image/svg+xml")
    stored = db.execute("select secret_ct from user_totp where user_id=%s", (data["user"],))
    assert started["secret"] not in stored.fetchone()["secret_ct"]

    wrong = client.post("/api/auth/two-factor/confirm", json={"code": "000000"})
    assert wrong.status_code == 401
    assert client.get("/api/auth/two-factor").json()["enabled"] is False

    confirmed = client.post(
        "/api/auth/two-factor/confirm", json={"code": code(started["secret"], clock)}
    )
    assert confirmed.status_code == 200
    assert len(confirmed.json()["recovery_codes"]) == 10
    status = client.get("/api/auth/two-factor").json()
    assert status["enabled"] is True and status["recovery_codes_remaining"] == 10
    assert audit_actions(db, data["user"]) == ["two_factor_enabled"]
    again = client.post("/api/auth/two-factor/setup", json={"password": PASSWORD})
    assert again.status_code == 409


def test_turning_it_on_signs_out_other_sessions(tf):
    client, _, data, clock = tf
    login(client, data)
    elsewhere = client.cookies.get("ats_session")
    client.cookies.clear()
    login(client, data)
    enable(client, clock)
    assert client.get("/api/auth/me").status_code == 200
    client.cookies.clear()
    stale = client.get("/api/auth/me", headers={"Authorization": f"Bearer {elsewhere}"})
    assert stale.status_code == 401


def test_sign_in_asks_for_a_code_and_accepts_each_code_once(tf):
    client, _, data, clock = tf
    login(client, data)
    secret, _ = enable(client, clock)
    client.post("/api/auth/logout")

    pending = password_step(client, data["email"])
    assert pending.status_code == 401
    assert pending.json()["detail"]["code"] == "two_factor_required"
    assert "ats_session" not in pending.cookies
    assert client.get("/api/auth/me").status_code == 401

    assert client.post("/api/auth/login/two-factor", json={"code": "123456"}).status_code == 401
    current = code(secret, clock)
    finished = client.post("/api/auth/login/two-factor", json={"code": current})
    assert finished.status_code == 200, finished.text
    assert finished.json()["email"] == data["email"]
    assert client.get("/api/auth/me").status_code == 200

    # The completed sign-in cannot be finished again, and the code is spent.
    again = client.post("/api/auth/login/two-factor", json={"code": current})
    assert again.status_code == 401
    client.post("/api/auth/logout")
    password_step(client, data["email"])
    replay = client.post("/api/auth/login/two-factor", json={"code": current})
    assert replay.status_code == 401


def test_a_code_without_the_password_step_is_refused(tf):
    client, _, data, clock = tf
    login(client, data)
    secret, _ = enable(client, clock)
    client.cookies.clear()
    refused = client.post("/api/auth/login/two-factor", json={"code": code(secret, clock)})
    assert refused.status_code == 401
    assert refused.json()["detail"]["code"] == "two_factor_expired"


def test_a_pending_sign_in_expires(tf):
    client, _, data, clock = tf
    login(client, data)
    secret, _ = enable(client, clock)
    client.post("/api/auth/logout")
    password_step(client, data["email"])
    _, db, _, _ = tf
    db.execute(
        "update two_factor_challenge set expires_at = %s where user_id=%s",
        (clock.now - dt.timedelta(seconds=1), data["user"]),
    )
    expired = client.post("/api/auth/login/two-factor", json={"code": code(secret, clock)})
    assert expired.status_code == 401
    assert expired.json()["detail"]["code"] == "two_factor_expired"


def test_recovery_codes_sign_in_once_each(tf):
    client, db, data, clock = tf
    login(client, data)
    _, codes = enable(client, clock)
    client.post("/api/auth/logout")

    password_step(client, data["email"])
    used = client.post("/api/auth/login/two-factor", json={"code": codes[0].upper()})
    assert used.status_code == 200, used.text
    assert client.get("/api/auth/two-factor").json()["recovery_codes_remaining"] == 9
    assert audit_actions(db, data["user"])[-1] == "recovery_code_used"

    client.post("/api/auth/logout")
    password_step(client, data["email"])
    assert client.post("/api/auth/login/two-factor", json={"code": codes[0]}).status_code == 401


def test_wrong_codes_lock_the_second_factor_across_sign_ins(tf):
    client, _, data, clock = tf
    login(client, data)
    secret, _ = enable(client, clock)
    client.post("/api/auth/logout")

    for attempt in range(settings().max_failed_logins):
        # A correct password each time must not reset the count.
        assert password_step(client, data["email"]).status_code == 401
        wrong = client.post("/api/auth/login/two-factor", json={"code": f"00000{attempt}"})
        assert wrong.status_code == 401
    password_step(client, data["email"])
    locked = client.post("/api/auth/login/two-factor", json={"code": code(secret, clock)})
    assert locked.status_code == 429


def test_turning_it_off_and_replacing_codes_need_password_and_code(tf):
    client, db, data, clock = tf
    login(client, data)
    secret, codes = enable(client, clock)

    no_code = client.post(
        "/api/auth/two-factor/recovery-codes", json={"password": PASSWORD, "code": "999999"}
    )
    assert no_code.status_code == 401
    replaced = client.post(
        "/api/auth/two-factor/recovery-codes",
        json={"password": PASSWORD, "code": code(secret, clock)},
    )
    assert replaced.status_code == 200
    fresh = replaced.json()["recovery_codes"]
    assert set(fresh).isdisjoint(codes)

    wrong_password = client.post(
        "/api/auth/two-factor/disable", json={"password": "wrong", "code": fresh[0]}
    )
    assert wrong_password.status_code == 401
    old_code = client.post(
        "/api/auth/two-factor/disable", json={"password": PASSWORD, "code": codes[1]}
    )
    assert old_code.status_code == 401
    off = client.post("/api/auth/two-factor/disable", json={"password": PASSWORD, "code": fresh[0]})
    assert off.status_code == 204
    assert client.get("/api/auth/two-factor").json()["enabled"] is False
    assert audit_actions(db, data["user"])[-3:] == [
        "recovery_codes_replaced",
        "recovery_code_used",
        "two_factor_disabled",
    ]

    client.post("/api/auth/logout")
    assert password_step(client, data["email"]).status_code == 200


def test_secrets_survive_key_rotation(tf, monkeypatch):
    client, _, data, clock = tf
    login(client, data)
    secret, _ = enable(client, clock)
    old = settings().two_factor_secret_keys
    monkeypatch.setenv("TWO_FACTOR_SECRET_KEYS", f"{Fernet.generate_key().decode()},{old}")
    settings.cache_clear()
    client.post("/api/auth/logout")
    password_step(client, data["email"])
    finished = client.post("/api/auth/login/two-factor", json={"code": code(secret, clock)})
    assert finished.status_code == 200


def switch_to(client, email):
    client.post("/api/auth/logout")
    client.cookies.clear()
    response = password_step(client, email)
    assert response.status_code == 200, response.text


def test_administrators_reset_a_member_who_lost_their_device(tf):
    client, db, data, clock = tf
    member = add_member(db, data["org"], "recruiter", "lost-phone@example.test", "Lost Phone")
    switch_to(client, "lost-phone@example.test")
    enable(client, clock)
    member_session = client.cookies.get("ats_session")

    switch_to(client, data["email"])
    team = client.get("/api/team").json()["members"]
    assert next(m for m in team if m["user_id"] == str(member))["two_factor_enabled"] is True
    assert client.post(f"/api/team/members/{data['user']}/two-factor/reset").status_code == 409

    reset = client.post(f"/api/team/members/{member}/two-factor/reset")
    assert reset.status_code == 200, reset.text
    assert audit_actions(db, member)[-1] == "two_factor_reset"
    again = client.post(f"/api/team/members/{member}/two-factor/reset")
    assert again.status_code == 404

    client.cookies.clear()
    revoked = client.get("/api/auth/me", headers={"Authorization": f"Bearer {member_session}"})
    assert revoked.status_code == 401
    assert password_step(client, "lost-phone@example.test").status_code == 200


def test_administrators_cannot_reset_owners_or_people_in_other_organizations(tf):
    client, db, data, clock = tf
    add_member(db, data["org"], "owner", "owner@example.test", "Owner")
    owner = db.execute("select id from app_user where email='owner@example.test'").fetchone()["id"]
    switch_to(client, "owner@example.test")
    enable(client, clock)

    elsewhere = db.execute(
        "insert into organization(name,slug) values('Elsewhere',%s) returning id",
        (data["slug"] + "-elsewhere",),
    ).fetchone()["id"]
    shared = add_member(db, data["org"], "recruiter", "shared@example.test", "Shared")
    db.execute(
        "insert into membership(org_id,user_id,role) values(%s,%s,'recruiter')", (elsewhere, shared)
    )
    client.post("/api/auth/logout")
    client.cookies.clear()
    # Two organizations: name one.
    named = client.post(
        "/api/auth/login",
        json={"email": "shared@example.test", "password": PASSWORD, "org_slug": data["slug"]},
    )
    assert named.status_code == 200, named.text
    enable(client, clock)

    switch_to(client, data["email"])
    assert client.post(f"/api/team/members/{owner}/two-factor/reset").status_code == 403
    assert client.post(f"/api/team/members/{shared}/two-factor/reset").status_code == 409


# ---------------------------------------------------------------------------
# Requiring it across an organization (migration 0064)
# ---------------------------------------------------------------------------


def require(client, required=True):
    return client.put("/api/auth/two-factor/organization", json={"required": required})


def test_only_someone_who_uses_it_can_require_it(tf):
    client, db, data, clock = tf
    login(client, data)
    before = client.get("/api/auth/two-factor/organization")
    assert before.status_code == 200, before.text
    assert before.json()["required"] is False
    assert before.json()["with_two_factor"] == 0

    # Not from an account that has not set it up itself.
    refused = require(client)
    assert refused.status_code == 409
    assert "your own two-factor sign-in" in refused.json()["detail"]

    # A recruiter can neither see the counts nor change the rule.
    add_member(db, data["org"], "recruiter", "rank-file@example.test", "Rank File")
    switch_to(client, "rank-file@example.test")
    assert client.get("/api/auth/two-factor/organization").status_code == 403
    assert require(client, False).status_code == 403

    switch_to(client, data["email"])
    enable(client, clock)
    required = require(client)
    assert required.status_code == 200, required.text
    assert required.json() == {
        "members": 2,
        "password_members": 2,
        "with_two_factor": 1,
        "without_two_factor": 1,
        "required": True,
    }
    assert "two_factor_required" in audit_actions(db, data["org"])

    lifted = require(client, False)
    assert lifted.status_code == 200 and lifted.json()["required"] is False
    assert "two_factor_requirement_removed" in audit_actions(db, data["org"])


def test_a_password_account_sets_it_up_before_a_session_exists(tf):
    client, db, data, clock = tf
    login(client, data)
    enable(client, clock)
    assert require(client).status_code == 200
    add_member(db, data["org"], "recruiter", "no-app@example.test", "No App")

    client.post("/api/auth/logout")
    client.cookies.clear()
    pending = password_step(client, "no-app@example.test")
    assert pending.status_code == 401
    assert pending.json()["detail"]["code"] == "two_factor_setup_required"
    # The password was right, and still no session.
    assert client.get("/api/auth/me").status_code == 401

    started = client.post("/api/auth/login/two-factor/setup")
    assert started.status_code == 200, started.text
    secret = started.json()["secret"]
    clock.tick()
    wrong = client.post("/api/auth/login/two-factor/enrol", json={"code": "000000"})
    assert wrong.status_code == 401
    assert client.get("/api/auth/me").status_code == 401

    enrolled = client.post(
        "/api/auth/login/two-factor/enrol", json={"code": code(secret, clock)}
    )
    assert enrolled.status_code == 200, enrolled.text
    assert enrolled.json()["email"] == "no-app@example.test"
    assert len(enrolled.json()["recovery_codes"]) == 10
    assert client.get("/api/auth/me").status_code == 200

    # And from now on it is an ordinary second factor, asked for at sign-in.
    clock.tick()
    client.post("/api/auth/logout")
    client.cookies.clear()
    again = password_step(client, "no-app@example.test")
    assert again.status_code == 401
    assert again.json()["detail"]["code"] == "two_factor_required"


def test_enrolment_needs_the_pending_sign_in_and_only_where_it_is_required(tf):
    client, db, data, clock = tf
    login(client, data)
    enable(client, clock)

    # Nobody may start one without having entered a password.
    client.post("/api/auth/logout")
    client.cookies.clear()
    assert client.post("/api/auth/login/two-factor/setup").status_code == 401
    blind = client.post("/api/auth/login/two-factor/enrol", json={"code": "123456"})
    assert blind.status_code == 401

    # And not where the organization does not require it: that is the account page's job.
    add_member(db, data["org"], "recruiter", "optional@example.test", "Optional")
    signed_in = password_step(client, "optional@example.test")
    assert signed_in.status_code == 200
    assert client.post("/api/auth/login/two-factor/setup").status_code == 401


def test_it_cannot_be_turned_off_while_the_organization_requires_it(tf):
    client, db, data, clock = tf
    login(client, data)
    secret, recovery = enable(client, clock)
    assert require(client).status_code == 200

    clock.tick()
    refused = client.post(
        "/api/auth/two-factor/disable", json={"password": PASSWORD, "code": code(secret, clock)}
    )
    assert refused.status_code == 409
    assert "required by Test" in refused.json()["detail"]
    assert client.get("/api/auth/two-factor").json()["enabled"] is True

    # Once it is not required, it comes off as it always did.
    assert require(client, False).status_code == 200
    clock.tick()
    off = client.post(
        "/api/auth/two-factor/disable", json={"password": PASSWORD, "code": code(secret, clock)}
    )
    assert off.status_code == 204, off.text
    assert recovery


def test_a_session_without_a_second_factor_cannot_switch_into_an_organization_that_requires_one(tf):
    client, db, data, clock = tf
    # A second organization, with the same person in both.
    other = db.execute(
        "insert into organization (name, slug) values ('Other', %s) returning id",
        (f"other-{data['slug']}",),
    ).fetchone()["id"]
    db.execute(
        "insert into membership (org_id, user_id, role, is_active) values (%s, %s, 'owner', true)",
        (other, data["user"]),
    )
    db.execute("update organization set require_two_factor = true where id = %s", (other,))

    # Belonging to two organizations, the sign-in has to name one.
    named = client.post(
        "/api/auth/login",
        json={"email": data["email"], "password": PASSWORD, "org_slug": data["slug"]},
    )
    assert named.status_code == 200, named.text
    blocked = client.post("/api/auth/switch", json={"org_id": str(other)})
    assert blocked.status_code == 403
    assert "requires two-factor sign-in" in blocked.json()["detail"]

    enable(client, clock)
    moved = client.post("/api/auth/switch", json={"org_id": str(other)})
    assert moved.status_code == 200, moved.text
    assert moved.json()["org_id"] == str(other)


def test_single_sign_on_accounts_are_not_asked_for_a_second_factor(tf):
    client, db, data, clock = tf
    login(client, data)
    enable(client, clock)
    assert require(client).status_code == 200
    # Someone with no password credential is counted separately and left alone.
    member = add_member(db, data["org"], "recruiter", "sso-person@example.test", "Sso Person")
    db.execute("delete from user_credential where user_id = %s", (member,))
    adoption = client.get("/api/auth/two-factor/organization").json()
    assert adoption["members"] == 2 and adoption["password_members"] == 1
    assert adoption["without_two_factor"] == 0
