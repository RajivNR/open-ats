"""Tests for authentication.

These check the properties, not the happy path. Authentication that works is
easy; authentication that fails safely is the part worth testing.

    DATABASE_URL=postgres://postgres:...@localhost:5432/postgres pytest db/test
"""

from __future__ import annotations

import asyncio

import pytest

from ats.core import auth
from ats.core.auth import (
    AccountLocked,
    AuthenticationFailed,
    SessionInvalid,
    WeakPassword,
    hash_password,
    token_hash,
)

PASSWORD = "correct-horse-battery-staple"


def run(coro):
    return asyncio.run(coro)


class _SyncConn:
    """Adapts the sync test connection to the async auth functions."""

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


@pytest.fixture
def account(conn, org):
    """The seeded user, given a password."""
    conn.execute(
        "insert into user_credential (user_id, kind, secret) values (%s,'password',%s)",
        (org["user"], hash_password(PASSWORD)),
    )
    return org


# ---------------------------------------------------------------------------
# Password handling
# ---------------------------------------------------------------------------


def test_password_hashes_are_salted_and_not_reversible():
    a, b = hash_password(PASSWORD), hash_password(PASSWORD)
    assert a != b, "identical passwords must not produce identical hashes"
    assert PASSWORD not in a
    assert a.startswith("$argon2")


def test_short_passwords_are_refused():
    with pytest.raises(WeakPassword):
        hash_password("short")


def test_the_session_token_is_never_stored(conn, account):
    token, _ = run(
        auth.issue_session(_SyncConn(conn), account["user"], account["org"])
    )
    stored = conn.execute("select token_hash from user_session").fetchone()
    assert stored["token_hash"] != token
    assert stored["token_hash"] == token_hash(token)
    # A dump of the table must not contain anything presentable as a token.
    assert token not in stored["token_hash"]


# ---------------------------------------------------------------------------
# Login
# ---------------------------------------------------------------------------


def test_correct_credentials_authenticate(conn, account):
    user_id = run(auth.authenticate(_SyncConn(conn), "rec@acme.test", PASSWORD))
    assert user_id == account["user"]


def test_a_wrong_password_is_refused(conn, account):
    with pytest.raises(AuthenticationFailed):
        run(auth.authenticate(_SyncConn(conn), "rec@acme.test", "wrong-password-here"))


def test_an_unknown_email_fails_identically_to_a_wrong_password(conn, account):
    """No user enumeration: both paths raise the same type with the same text."""
    with pytest.raises(AuthenticationFailed) as unknown:
        run(auth.authenticate(_SyncConn(conn), "nobody@acme.test", PASSWORD))
    with pytest.raises(AuthenticationFailed) as wrong:
        run(auth.authenticate(_SyncConn(conn), "rec@acme.test", "wrong-password-here"))
    assert str(unknown.value) == str(wrong.value)


def test_a_disabled_account_cannot_sign_in(conn, account):
    conn.execute("update app_user set is_active = false where id = %s", (account["user"],))
    with pytest.raises(AuthenticationFailed):
        run(auth.authenticate(_SyncConn(conn), "rec@acme.test", PASSWORD))


def test_repeated_failures_lock_the_account(conn, account):
    for _ in range(5):
        with pytest.raises(AuthenticationFailed):
            run(auth.authenticate(_SyncConn(conn), "rec@acme.test", "wrong-password-here"))

    # Locked, and now even the correct password is refused.
    with pytest.raises(AccountLocked):
        run(auth.authenticate(_SyncConn(conn), "rec@acme.test", PASSWORD))


def test_a_successful_login_clears_the_failure_count(conn, account):
    for _ in range(3):
        with pytest.raises(AuthenticationFailed):
            run(auth.authenticate(_SyncConn(conn), "rec@acme.test", "wrong-password-here"))
    run(auth.authenticate(_SyncConn(conn), "rec@acme.test", PASSWORD))
    row = conn.execute("select failed_attempts, locked_until from user_credential").fetchone()
    assert row["failed_attempts"] == 0
    assert row["locked_until"] is None


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------


def test_a_session_resolves_to_the_right_principal(conn, account):
    token, _ = run(auth.issue_session(_SyncConn(conn), account["user"], account["org"]))
    context = run(auth.resolve_session(_SyncConn(conn), token))
    assert context.principal.user_id == account["user"]
    assert context.principal.org_id == account["org"]
    assert context.role == "recruiter"


def test_an_unknown_token_is_refused(conn, account):
    with pytest.raises(SessionInvalid):
        run(auth.resolve_session(_SyncConn(conn), "not-a-real-token"))


def test_an_empty_token_is_refused(conn, account):
    with pytest.raises(SessionInvalid):
        run(auth.resolve_session(_SyncConn(conn), ""))


def test_a_revoked_session_stops_working(conn, account):
    token, _ = run(auth.issue_session(_SyncConn(conn), account["user"], account["org"]))
    run(auth.revoke_session(_SyncConn(conn), token))
    with pytest.raises(SessionInvalid):
        run(auth.resolve_session(_SyncConn(conn), token))


def test_an_expired_session_stops_working(conn, account):
    token, _ = run(auth.issue_session(_SyncConn(conn), account["user"], account["org"]))
    conn.execute("update user_session set expires_at = now() - interval '1 second'")
    with pytest.raises(SessionInvalid):
        run(auth.resolve_session(_SyncConn(conn), token))


def test_an_idle_session_stops_working(conn, account):
    """The absolute clock is still fine; the idle one has run out."""
    token, _ = run(auth.issue_session(_SyncConn(conn), account["user"], account["org"]))
    conn.execute("update user_session set idle_expires_at = now() - interval '1 second'")
    with pytest.raises(SessionInvalid):
        run(auth.resolve_session(_SyncConn(conn), token))


def test_removing_someone_from_an_organization_revokes_access_immediately(conn, account):
    """Membership is re-read per request, not trusted from the session."""
    token, _ = run(auth.issue_session(_SyncConn(conn), account["user"], account["org"]))
    run(auth.resolve_session(_SyncConn(conn), token))  # works now

    conn.execute(
        "update membership set is_active = false where user_id = %s", (account["user"],)
    )
    with pytest.raises(SessionInvalid):
        run(auth.resolve_session(_SyncConn(conn), token))


def test_a_session_cannot_be_issued_for_an_organization_you_do_not_belong_to(conn, account):
    other = conn.execute(
        "insert into organization (name, slug) values ('Other','other') returning id"
    ).fetchone()
    with pytest.raises(SessionInvalid):
        run(auth.issue_session(_SyncConn(conn), account["user"], other["id"]))


def test_changing_a_password_signs_out_every_session(conn, account):
    first, _ = run(auth.issue_session(_SyncConn(conn), account["user"], account["org"]))
    second, _ = run(auth.issue_session(_SyncConn(conn), account["user"], account["org"]))

    run(auth.set_password(_SyncConn(conn), account["user"], "a-brand-new-passphrase"))

    for token in (first, second):
        with pytest.raises(SessionInvalid):
            run(auth.resolve_session(_SyncConn(conn), token))
    # And the new password works.
    assert run(auth.authenticate(_SyncConn(conn), "rec@acme.test", "a-brand-new-passphrase"))


# ---------------------------------------------------------------------------
# Switching organization
# ---------------------------------------------------------------------------


@pytest.fixture
def second_org(conn, account):
    other = conn.execute(
        "insert into organization (name, slug) values ('Other Co','other') returning id"
    ).fetchone()
    conn.execute(
        "insert into membership (org_id, user_id, role) values (%s,%s,'admin')",
        (other["id"], account["user"]),
    )
    return other["id"]


def test_switching_repoints_the_same_session(conn, account, second_org):
    token, _ = run(auth.issue_session(_SyncConn(conn), account["user"], account["org"]))
    run(auth.switch_organization(_SyncConn(conn), token, second_org))

    context = run(auth.resolve_session(_SyncConn(conn), token))
    assert context.principal.org_id == second_org
    assert context.role == "admin", "role should come from the new organization"

    count = conn.execute("select count(*) n from user_session").fetchone()
    assert count["n"] == 1, "switching must not leave a second live session"


def test_switching_to_an_organization_you_do_not_belong_to_is_refused(conn, account):
    stranger = conn.execute(
        "insert into organization (name, slug) values ('Stranger','stranger') returning id"
    ).fetchone()
    token, _ = run(auth.issue_session(_SyncConn(conn), account["user"], account["org"]))
    with pytest.raises(SessionInvalid):
        run(auth.switch_organization(_SyncConn(conn), token, stranger["id"]))


def test_memberships_exclude_inactive_ones(conn, account, second_org):
    conn.execute(
        "update membership set is_active = false where org_id = %s", (second_org,)
    )
    rows = run(auth.memberships(_SyncConn(conn), account["user"]))
    assert [r["org_slug"] for r in rows] == ["acme"]


# ---------------------------------------------------------------------------
# The same flow, as the unprivileged role the API actually uses
# ---------------------------------------------------------------------------


def test_login_works_as_the_restricted_application_role(dsn):
    """Regression: the whole login path is invisible under row-level security.

    app_user, membership and organization are all gated on the tenant context,
    and authentication runs before that context exists. Every other test in this
    file passes as the owner, where those policies do not apply, so none of them
    caught it. Migration 0013 is the fix and this is the test that fails
    without it.

    Uses its own committed data, because the restricted connection is a
    different session and cannot see an uncommitted transaction.
    """
    import psycopg
    from psycopg.rows import dict_row

    with psycopg.connect(dsn, row_factory=dict_row, autocommit=True) as owner:
        org = owner.execute(
            "insert into organization (name, slug) values ('Rls Co','rls') returning id"
        ).fetchone()
        user = owner.execute(
            "insert into app_user (email, full_name)"
            " values ('rls@acme.test','Rls User') returning id"
        ).fetchone()
        owner.execute(
            "insert into membership (org_id, user_id, role) values (%s,%s,'recruiter')",
            (org["id"], user["id"]),
        )
        owner.execute(
            "insert into user_credential (user_id, kind, secret) values (%s,'password',%s)",
            (user["id"], hash_password(PASSWORD)),
        )

        try:
            with psycopg.connect(dsn, row_factory=dict_row, autocommit=True) as app:
                app.execute('set role "ats_app"')

                user_id = run(auth.authenticate(_SyncConn(app), "rls@acme.test", PASSWORD))
                assert user_id == user["id"]

                rows = run(auth.memberships(_SyncConn(app), user_id))
                assert [r["org_slug"] for r in rows] == ["rls"]

                token, _ = run(auth.issue_session(_SyncConn(app), user_id, org["id"]))
                context = run(auth.resolve_session(_SyncConn(app), token))
                assert context.principal.org_id == org["id"]
                assert context.role == "recruiter"
        finally:
            owner.execute("delete from user_session where user_id = %s", (user["id"],))
            owner.execute("delete from user_credential where user_id = %s", (user["id"],))
            owner.execute("delete from membership where user_id = %s", (user["id"],))
            owner.execute("delete from app_user where id = %s", (user["id"],))
            owner.execute("delete from organization where id = %s", (org["id"],))


def test_the_restricted_role_cannot_read_identity_tables_directly(app_conn):
    """The exception is the three functions, not the tables behind them."""
    users = app_conn.execute("select count(*) n from app_user").fetchone()
    orgs = app_conn.execute("select count(*) n from organization").fetchone()
    assert users["n"] == 0, "app_user should be invisible without tenant context"
    assert orgs["n"] == 0, "organization should be invisible without tenant context"
