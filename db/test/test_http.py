"""Exercise real HTTP boundaries, sessions, RLS and committed transactions."""

from __future__ import annotations

import asyncio
import uuid

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from ats.config import settings
from ats.core.auth import hash_password
from ats.core.email_config import remember_site_address

PASSWORD = "correct-horse-battery-staple"


@pytest.fixture
def http(http_dsn, monkeypatch, tmp_path):
    from ats.api.main import app

    monkeypatch.setenv("DATABASE_URL", http_dsn)
    monkeypatch.setenv("STORAGE_ROOT", str(tmp_path))
    monkeypatch.setenv("RESUME_PARSER", "heuristic")
    # A real installation has an address, and every emailed link is built on it.
    # Tests of what happens without one set it empty themselves.
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://ats.example.test")
    # Background work runs only where a test runs it.
    monkeypatch.setenv("RUN_WORKER", "false")
    # The key sealing saved mail passwords, kept out of the checkout.
    monkeypatch.setenv("EMAIL_SECRET_KEYS", "")
    monkeypatch.setenv("SECRET_KEY_FILE", str(tmp_path / "secret.key"))
    settings.cache_clear()
    remember_site_address("")
    slug = "test-" + uuid.uuid4().hex[:12]
    with psycopg.connect(http_dsn, autocommit=True, row_factory=dict_row) as db:
        org = db.execute(
            "insert into organization(name,slug) values('Test',%s) returning id", (slug,)
        ).fetchone()["id"]
        user = db.execute(
            "insert into app_user(email,full_name) values(%s,'Owner') returning id",
            (slug + "@example.test",),
        ).fetchone()["id"]
        db.execute("insert into membership(org_id,user_id,role) values(%s,%s,'admin')", (org, user))
        db.execute(
            "insert into user_credential(user_id,kind,secret) values(%s,'password',%s)",
            (user, hash_password(PASSWORD)),
        )
        db.execute("select install_org_defaults(%s)", (org,))
        job = db.execute(
            "insert into job(org_id,reference,title,status,created_by) "
            "values(%s,'TEST','Engineer','open',%s) returning id",
            (org, user),
        ).fetchone()["id"]
        db.execute(
            "insert into job_posting(org_id,job_id,channel_id,title,body_md,status) "
            "select %s,%s,id,'Engineer','Build things','published' "
            "from posting_channel where org_id=%s",
            (org, job, org),
        )
        db.execute("delete from public_upload_limit")
        # One per installation, and every test module shares this database.
        db.execute("truncate installation_setting")
        with TestClient(
            app,
            base_url="https://testserver",
            client=("127.0.0.1", 50000),
            backend_options={"loop_factory": asyncio.SelectorEventLoop},
        ) as client:
            yield (
                client,
                db,
                {
                    "org": org,
                    "user": user,
                    "job": job,
                    "slug": slug,
                    "email": slug + "@example.test",
                },
            )
    settings.cache_clear()
    remember_site_address("")


def server_mail(monkeypatch, sender=None):
    """Email through the server's own account, EMAIL_BACKEND=smtp and SMTP_*.

    The fallback for an organization that has set nothing up under Integrations
    → Email. `sender` stands in for the mail server.
    """
    monkeypatch.setenv("EMAIL_BACKEND", "smtp")
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("SMTP_FROM_ADDRESS", "jobs@example.test")
    settings.cache_clear()
    if sender is not None:
        monkeypatch.setattr("ats.core.messaging.get_email_sender", lambda config: sender)


def login(client, data):
    response = client.post("/api/auth/login", json={"email": data["email"], "password": PASSWORD})
    assert response.status_code == 200, response.text


def apply(client, data, draft=None):
    response = client.post(
        f"/api/careers/{data['slug']}/jobs/{data['job']}/apply",
        json={
            "first_name": "Ada",
            "last_name": "Lovelace",
            "email": "ada@example.test",
            "consent_to_processing": True,
            "draft_token": draft,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["application_id"]


def add_member(db, org, role, email, full_name="Member"):
    user = db.execute(
        "insert into app_user(email,full_name) values(%s,%s) returning id",
        (email, full_name),
    ).fetchone()["id"]
    db.execute(
        "insert into membership(org_id,user_id,role) values(%s,%s,%s)", (org, user, role)
    )
    db.execute(
        "insert into user_credential(user_id,kind,secret) values(%s,'password',%s)",
        (user, hash_password(PASSWORD)),
    )
    return user


def approve_offer(client, db, data, actions_url):
    """Approve as a second administrator, since an offer's author may not approve it,
    then sign the test's own user back in."""
    email = f"approver-{data['slug']}@example.test"
    if not db.execute("select 1 from app_user where email = %s", (email,)).fetchone():
        add_member(db, data["org"], "admin", email, "Avery Approver")
    switch_user(client, email)
    approved = client.post(
        actions_url, json={"expected_status": "pending_approval", "action": "approve"}
    )
    switch_user(client, data["email"])
    assert approved.status_code == 200, approved.text
    return approved


def switch_user(client, email):
    client.post("/api/auth/logout")
    client.cookies.clear()
    response = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text


def test_http_failed_logins_commit_the_counter(http):
    client, db, data = http
    for _ in range(5):
        assert (
            client.post(
                "/api/auth/login", json={"email": data["email"], "password": "wrong"}
            ).status_code
            == 401
        )
    row = db.execute(
        "select failed_attempts from user_credential where user_id=%s", (data["user"],)
    ).fetchone()
    assert row["failed_attempts"] == 5
    assert (
        client.post(
            "/api/auth/login", json={"email": data["email"], "password": PASSWORD}
        ).status_code
        == 429
    )


def test_logout_expires_the_browser_cookie(http):
    client, _, data = http
    login(client, data)
    response = client.post("/api/auth/logout")
    assert response.status_code == 204
    assert "Max-Age=0" in response.headers["set-cookie"]
    assert client.get("/api/auth/me").status_code == 401


def test_public_intake_persists_profile_and_hire(http):
    client, db, data = http
    response = client.post(
        f"/api/careers/{data['slug']}/draft",
        files={
            "file": (
                "cv.txt",
                b"Ada Lovelace\nada@example.test\nSkills\nPython, PostgreSQL\n",
                "text/plain",
            )
        },
    )
    assert response.status_code == 201, response.text
    application = apply(client, data, response.json()["draft_token"])
    login(client, data)
    candidate = db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]
    profile = client.get(f"/api/candidates/{candidate}/profile").json()
    assert {s["name"] for s in profile["skills"]} == {"Python", "PostgreSQL"}
    assert profile["latest_parse"] is not None
    stage = db.execute(
        "select id from job_stage where job_id=%s and kind='hired'", (data["job"],)
    ).fetchone()["id"]
    response = client.post(
        f"/api/applications/{application}/advance", json={"to_stage_id": str(stage)}
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "hired"
    assert client.get(f"/api/jobs/{data['job']}/board").json()["cards"] == []


def test_interviewer_cannot_reject_or_edit_candidate(http):
    client, db, data = http
    application = apply(client, data)
    db.execute("update membership set role='interviewer' where user_id=%s", (data["user"],))
    db.execute(
        "insert into job_team_member(org_id,job_id,user_id,role) values(%s,%s,%s,'interviewer')",
        (data["org"], data["job"], data["user"]),
    )
    login(client, data)
    reason = db.execute(
        "select id from reason_code where org_id=%s and code='skills_gap'", (data["org"],)
    ).fetchone()["id"]
    response = client.post(
        f"/api/applications/{application}/reject", json={"reason_code_id": str(reason)}
    )
    assert response.status_code in (403, 404, 422), response.text
    assert (
        db.execute("select status from application where id=%s", (application,)).fetchone()[
            "status"
        ]
        == "active"
    )
    candidate = db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]
    assert client.post(f"/api/candidates/{candidate}/confirm-all").status_code == 403


def test_unpublished_and_confidential_roles_refuse_public_submission(http):
    client, db, data = http
    hidden = db.execute(
        "insert into job(org_id,reference,title,status,is_confidential) "
        "values(%s,'HIDDEN','Private','open',true) returning id",
        (data["org"],),
    ).fetchone()["id"]
    response = client.post(
        f"/api/careers/{data['slug']}/jobs/{hidden}/apply",
        json={
            "first_name": "Ada",
            "last_name": "Lovelace",
            "email": "ada@example.test",
            "consent_to_processing": True,
        },
    )
    assert response.status_code == 404, response.text


def test_sso_callback_requires_initiating_browser(http):
    client, _, _ = http
    assert client.get("/api/auth/sso/callback?state=attacker&code=code").status_code == 401


def test_disguised_binary_upload_is_rejected(http):
    client, _, data = http
    response = client.post(
        f"/api/careers/{data['slug']}/draft",
        files={"file": ("cv.pdf", b"not a PDF", "application/pdf")},
    )
    assert response.status_code == 415


def test_password_change_clears_cookie_and_revokes_all_sessions(http):
    client, db, data = http
    login(client, data)
    response = client.post(
        "/api/auth/password",
        json={
            "current_password": PASSWORD,
            "new_password": "a-new-password-with-enough-length",
        },
    )
    assert response.status_code == 204, response.text
    assert "Max-Age=0" in response.headers["set-cookie"]
    assert client.get("/api/auth/me").status_code == 401
    assert (
        db.execute(
            "select count(*) n from user_session where user_id=%s and revoked_at is null",
            (data["user"],),
        ).fetchone()["n"]
        == 0
    )


def test_password_change_failures_commit_the_counter(http):
    client, db, data = http
    login(client, data)
    for _ in range(5):
        response = client.post(
            "/api/auth/password",
            json={
                "current_password": "wrong",
                "new_password": "a-new-password-with-enough-length",
            },
        )
        assert response.status_code == 401
    assert (
        db.execute(
            "select failed_attempts from user_credential where user_id=%s", (data["user"],)
        ).fetchone()["failed_attempts"]
        == 5
    )


@pytest.mark.parametrize(
    "change",
    [
        "update job set status='closed' where id=%s",
        "update job set is_confidential=true where id=%s",
        "update job_posting set status='unpublished' where job_id=%s",
        "update posting_channel set is_active=false where id in "
        "(select channel_id from job_posting where job_id=%s)",
    ],
)
def test_ineligible_jobs_disappear_and_refuse_applications(http, change):
    client, db, data = http
    db.execute(change, (data["job"],))
    root = f"/api/careers/{data['slug']}"
    assert client.get(root + f"/jobs/{data['job']}").status_code == 404
    assert (
        client.post(
            root + f"/jobs/{data['job']}/apply",
            json={
                "first_name": "Ada",
                "last_name": "Lovelace",
                "email": "ada@example.test",
                "consent_to_processing": True,
            },
        ).status_code
        == 404
    )
    assert (
        db.execute("select count(*) n from application where job_id=%s", (data["job"],)).fetchone()[
            "n"
        ]
        == 0
    )


@pytest.mark.parametrize("fields", [{"email": "not-an-email"}, {"first_name": "   "}])
def test_invalid_public_identity_is_a_validation_error(http, fields):
    client, _, data = http
    response = client.post(
        f"/api/careers/{data['slug']}/jobs/{data['job']}/apply",
        json={
            "first_name": "Ada",
            "last_name": "Lovelace",
            "email": "ada@example.test",
            "consent_to_processing": True,
            **fields,
        },
    )
    assert response.status_code == 422


def test_public_upload_limit_survives_rejected_requests(http):
    client, db, data = http
    # Fixed current window avoids a minute boundary making this test flaky.
    db.execute(
        "insert into public_upload_limit values(md5('127.0.0.1'),date_trunc('minute',now()),10)"
    )
    response = client.post(
        f"/api/careers/{data['slug']}/draft",
        files={"file": ("cv.txt", b"Ada Lovelace", "text/plain")},
    )
    assert response.status_code == 429
    row = db.execute("select attempts from public_upload_limit").fetchone()
    assert row["attempts"] == 11


def test_job_applications_list_carries_contact_details_and_closed_applications(http):
    client, db, data = http
    application = apply(client, data)
    candidate = db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]
    db.execute(
        "update candidate set current_company='Analytical Engines' where id=%s", (candidate,)
    )
    db.execute(
        "insert into candidate_phone(org_id,candidate_id,phone,is_primary)"
        " values(%s,%s,'+44 20 7946 0000',true)",
        (data["org"], candidate),
    )
    # Two institutions: position decides which one the list shows.
    db.execute(
        "insert into candidate_education(org_id,candidate_id,institution,position,source)"
        " values(%s,%s,'Bletchley Park',1,'recruiter'),(%s,%s,'Trinity College',0,'recruiter')",
        (data["org"], candidate, data["org"], candidate),
    )
    login(client, data)

    rows = client.get(f"/api/jobs/{data['job']}/applications")
    assert rows.status_code == 200, rows.text
    assert len(rows.json()) == 1
    row = rows.json()[0]
    assert row["name"] == "Ada Lovelace"
    assert row["email"] == "ada@example.test"
    assert row["phone"] == "+44 20 7946 0000"
    assert row["current_company"] == "Analytical Engines"
    assert row["college"] == "Trinity College"
    assert row["status"] == "active"

    # The board drops anyone no longer active; this list is who applied, so a
    # rejected candidate stays on it.
    # Any reason that needs no note. Without the filter and an order, an
    # unordered "limit 1" sometimes chose one that does, and the test failed
    # with "This reason requires a note".
    reason = db.execute(
        "select id from reason_code where org_id=%s and category='rejection'"
        " and not requires_note order by code limit 1",
        (data["org"],),
    ).fetchone()["id"]
    rejected = client.post(
        f"/api/applications/{application}/reject", json={"reason_code_id": str(reason)}
    )
    assert rejected.status_code == 200, rejected.text
    assert client.get(f"/api/jobs/{data['job']}/board").json()["cards"] == []
    after = client.get(f"/api/jobs/{data['job']}/applications").json()
    assert [r["status"] for r in after] == ["rejected"]
    assert after[0]["email"] == "ada@example.test"


def test_job_applications_list_refused_without_access_to_the_job(http):
    client, db, data = http
    apply(client, data)
    db.execute("update job set created_by=null,is_confidential=true where id=%s", (data["job"],))
    db.execute("update membership set role='recruiter' where user_id=%s", (data["user"],))
    login(client, data)
    assert client.get(f"/api/jobs/{data['job']}/applications").status_code == 404


def test_recruiter_sees_only_assigned_jobs_and_candidates(http):
    client, db, data = http
    application = apply(client, data)
    candidate = db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]
    db.execute("update job set created_by=null,is_confidential=true where id=%s", (data["job"],))
    db.execute("update membership set role='recruiter' where user_id=%s", (data["user"],))
    login(client, data)
    assert client.get("/api/jobs").json() == []
    assert client.get(f"/api/jobs/{data['job']}/board").status_code == 404
    assert client.get(f"/api/candidates/{candidate}/profile").status_code == 404
    assert client.get("/api/candidates/search").json()["total"] == 0
    assert client.post(f"/api/jobs/{data['job']}/unpublish").status_code == 403
    with db.transaction():
        db.execute("set local role ats_app")
        db.execute(
            "select set_config('ats.org_id',%s,true),set_config('ats.user_id',%s,true)",
            (str(data["org"]), str(data["user"])),
        )
        assert (
            db.execute(
                "select * from candidate_email where candidate_id=%s", (candidate,)
            ).fetchall()
            == []
        )
        assert (
            db.execute("select * from job_stage where job_id=%s", (data["job"],)).fetchall() == []
        )
    db.execute(
        "insert into job_team_member(org_id,job_id,user_id,role) values(%s,%s,%s,'recruiter')",
        (data["org"], data["job"], data["user"]),
    )
    assert client.get(f"/api/jobs/{data['job']}/board").status_code == 200
    assert client.get(f"/api/candidates/{candidate}/profile").status_code == 200


def test_view_only_recruiter_cannot_publish_assigned_job(http):
    client, db, data = http
    db.execute("update job set created_by=null where id=%s", (data["job"],))
    db.execute("update membership set role='recruiter' where user_id=%s", (data["user"],))
    db.execute(
        "insert into job_team_member(org_id,job_id,user_id,role) values(%s,%s,%s,'interviewer')",
        (data["org"], data["job"], data["user"]),
    )
    login(client, data)
    assert client.get(f"/api/jobs/{data['job']}").status_code == 200
    assert (
        client.post(
            f"/api/jobs/{data['job']}/publish", json={"body_md": "Unauthorized change"}
        ).status_code
        == 403
    )
    assert client.post(f"/api/jobs/{data['job']}/unpublish").status_code == 403


def test_duplicate_and_cross_job_decisions_are_refused(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    stages = db.execute(
        "select id from job_stage where job_id=%s order by position", (data["job"],)
    ).fetchall()
    url = f"/api/applications/{application}/advance"
    assert client.post(url, json={"to_stage_id": str(stages[1]["id"])}).status_code == 200
    assert client.post(url, json={"to_stage_id": str(stages[1]["id"])}).status_code == 422
    other = db.execute(
        "insert into job(org_id,reference,title) values(%s,'OTHER','Other') returning id",
        (data["org"],),
    ).fetchone()["id"]
    foreign = db.execute("select id from job_stage where job_id=%s limit 1", (other,)).fetchone()[
        "id"
    ]
    assert client.post(url, json={"to_stage_id": str(foreign)}).status_code == 422
    assert client.post(url, json={"to_stage_id": str(stages[-1]["id"])}).json()["status"] == "hired"
    assert client.post(url, json={"to_stage_id": str(stages[2]["id"])}).status_code == 422
    assert (
        db.execute(
            "select count(*) n from decision where application_id=%s", (application,)
        ).fetchone()["n"]
        == 3
    )


@pytest.fixture
def oidc(http, monkeypatch):
    from ats.core import sso

    client, db, data = http
    domain = data["slug"] + ".example.test"
    email = "member@" + domain
    db.execute("update app_user set email=%s where id=%s", (email, data["user"]))
    provider = db.execute(
        "insert into identity_provider(org_id,protocol,name,issuer,client_id,"
        "client_secret,is_active) "
        "values(%s,'oidc','Test','https://idp.example.test','client','secret',true) returning id",
        (data["org"],),
    ).fetchone()["id"]
    db.execute(
        "insert into sso_domain(org_id,identity_provider_id,domain,verified_at) "
        "values(%s,%s,%s,now())",
        (data["org"], provider, domain),
    )

    async def discover(issuer):
        return {"issuer": issuer, "authorization_endpoint": issuer + "/authorize"}

    async def exchange(*args):
        return {"id_token": "test-token"}

    async def verify(*args):
        return sso.Assertion("subject", email, "Member")

    monkeypatch.setattr(sso, "discover", discover)
    monkeypatch.setattr(sso, "exchange_code", exchange)
    monkeypatch.setattr(sso, "verify_id_token", verify)
    response = client.get(f"/api/auth/sso/start?provider_id={provider}", follow_redirects=False)
    assert response.status_code == 303
    state = client.cookies.get("ats_sso_state")
    assert state
    return client, db, state


def test_sso_browser_binding_and_successful_callback(oidc):
    client, db, state = oidc
    url = f"/api/auth/sso/callback?state={state}&code=code"
    client.cookies.clear()
    assert client.get(url).status_code == 401
    assert (
        db.execute("select consumed_at from sso_login_request where state=%s", (state,)).fetchone()[
            "consumed_at"
        ]
        is None
    )
    client.cookies.set("ats_sso_state", state)
    response = client.get(url, follow_redirects=False)
    assert response.status_code == 303
    assert any(
        "ats_sso_state" in h and "Max-Age=0" in h for h in response.headers.get_list("set-cookie")
    )
    assert client.get("/api/auth/me").status_code == 200
    client.cookies.set("ats_sso_state", state)
    assert client.get(url, follow_redirects=False).status_code == 401


def test_failed_sso_exchange_does_not_restore_consumed_state(oidc, monkeypatch):
    from ats.core import sso

    client, db, state = oidc

    async def fail(*args):
        raise sso.SsoError("Provider refused the code")

    monkeypatch.setattr(sso, "exchange_code", fail)
    assert client.get(f"/api/auth/sso/callback?state={state}&code=code").status_code == 401
    assert (
        db.execute("select consumed_at from sso_login_request where state=%s", (state,)).fetchone()[
            "consumed_at"
        ]
        is not None
    )


@pytest.mark.parametrize("route", ["public", "recruiter"])
def test_model_registration_checked_before_either_intake_calls_parser(http, monkeypatch, route):
    from ats.api.routers import candidate_intake, careers

    client, _, data = http

    class UnapprovedParser:
        model_key = "unapproved"
        model_version = "1"

        async def parse(self, *args):
            pytest.fail("unapproved parser was called")

    monkeypatch.setattr(careers, "get_parser", UnapprovedParser)
    monkeypatch.setattr(candidate_intake, "get_parser", UnapprovedParser)
    if route == "public":
        url = f"/api/careers/{data['slug']}/draft"
        expected = 503
    else:
        app_id = apply(client, data)
        _, db, _ = http
        candidate = db.execute(
            "select candidate_id from application where id=%s", (app_id,)
        ).fetchone()["candidate_id"]
        login(client, data)
        url = f"/api/candidates/{candidate}/resume"
        expected = 409
    response = client.post(url, files={"file": ("cv.txt", b"Ada Lovelace", "text/plain")})
    assert response.status_code == expected


@pytest.mark.parametrize("route", ["public", "recruiter"])
def test_registered_model_parse_is_logged_and_saved_on_both_intakes(http, monkeypatch, route):
    from ats.api.routers import candidate_intake, careers
    from ats.core.parsing.types import ParsedResume, ParseOutcome

    client, db, data = http
    resume = ParsedResume(
        first_name="Machine",
        last_name="Name",
        preferred_name="Countess",
        emails=["parsed@example.test"],
        skills=["Python"],
        links=[{"kind": "portfolio", "url": "https://example.test/ada"}],
        work_experience=[{"company": "Analytical Engines", "title": "Programmer"}],
        education=[{"institution": "Home School", "degree": "Mathematics", "grade": "A"}],
    )
    db.execute(
        "insert into ai_model(org_id,key,name,provider,version,purpose,risk_tier,"
        "is_active,approved_by,approved_at) "
        "values(%s,'test-parser','Test parser','internal','1','resume_parse',"
        "'limited',true,%s,now())",
        (data["org"], data["user"]),
    )

    class RegisteredParser:
        model_key = "test-parser"
        model_version = "1"

        async def parse(self, *args):
            return ParseOutcome(
                resume=resume,
                raw={"provider_wrapper": "not a profile"},
                status="succeeded",
                parser_name="test",
                parser_version="1",
                model_key=self.model_key,
                model_version=self.model_version,
            )

    monkeypatch.setattr(careers, "get_parser", RegisteredParser)
    monkeypatch.setattr(candidate_intake, "get_parser", RegisteredParser)
    upload = {"file": ("cv.txt", b"Ada Lovelace", "text/plain")}
    if route == "public":
        response = client.post(f"/api/careers/{data['slug']}/draft", files=upload)
        assert response.status_code == 201, response.text
        app_id = apply(client, data, response.json()["draft_token"])
    else:
        app_id = apply(client, data)
    candidate = db.execute(
        "select candidate_id from application where id=%s", (app_id,)
    ).fetchone()["candidate_id"]
    login(client, data)
    if route == "recruiter":
        response = client.post(f"/api/candidates/{candidate}/resume", files=upload)
        assert response.status_code == 201, response.text
    result = client.get(f"/api/candidates/{candidate}/profile")
    assert result.status_code == 200, result.text
    assert result.json()["candidate"]["first_name"] == "Ada"
    assert result.json()["work_experience"][0]["company"] == "Analytical Engines"
    assert result.json()["education"][0]["institution"] == "Home School"
    assert result.json()["skills"][0]["name"] == "Python"
    assert (
        db.execute(
            "select count(*) n from candidate_link where candidate_id=%s", (candidate,)
        ).fetchone()["n"]
        == 1
    )
    rows = db.execute(
        "select r.id from resume_parse p join model_run r on r.id=p.model_run_id "
        "join document d on d.id=p.document_id where d.candidate_id=%s",
        (candidate,),
    ).fetchall()
    assert len(rows) == 1
    assert (
        db.execute(
            "select grade from candidate_education where candidate_id=%s", (candidate,)
        ).fetchone()["grade"]
        == "A"
    )


def test_same_cv_uploaded_for_two_candidates_has_distinct_ownership(http):
    client, db, data = http
    apply(client, data)
    second = db.execute(
        "insert into candidate(org_id,first_name,last_name) "
        "values(%s,'Grace','Hopper') returning id",
        (data["org"],),
    ).fetchone()["id"]
    first = db.execute(
        "select candidate_id from application where job_id=%s", (data["job"],)
    ).fetchone()["candidate_id"]
    login(client, data)
    ids = []
    for candidate in (first, second):
        response = client.post(
            f"/api/candidates/{candidate}/resume",
            files={"file": ("cv.txt", b"A Shared Resume", "text/plain")},
        )
        assert response.status_code == 201, response.text
        ids.append(response.json()["document_id"])
    assert len(set(ids)) == 2
    assert (
        db.execute(
            "select count(distinct storage_key) n from document where id=any(%s::uuid[])", (ids,)
        ).fetchone()["n"]
        == 2
    )


def test_admin_can_create_and_publish_a_job(http):
    client, _, data = http
    login(client, data)
    response = client.post("/api/jobs", json={"reference": "NEW", "title": "New role"})
    assert response.status_code == 201, response.text
    job = response.json()["job_id"]
    assert client.patch(f"/api/jobs/{job}", json={"status": "open"}).status_code == 200
    response = client.post(f"/api/jobs/{job}/publish", json={"body_md": "Build software"})
    assert response.status_code == 200, response.text
    assert client.get(f"/api/careers/{data['slug']}/jobs/{job}").status_code == 200


def test_a_write_is_committed_before_its_response_is_sent(http):
    """A screen that reloads on success must read what it just saved.

    The transaction commits in a dependency's teardown, and FastAPI runs that
    after the response by default. Watch the wire: when the response starts,
    another connection must already see the row.
    """
    client, db, data = http
    login(client, data)
    transport = client._transport
    inner = transport.app
    seen: list[bool] = []

    async def watching(scope, receive, send):
        async def observed(message):
            if message["type"] == "http.response.start" and scope["path"] == "/api/jobs":
                row = db.execute(
                    "select 1 from job where org_id=%s and reference='COMMITTED'", (data["org"],)
                ).fetchone()
                seen.append(row is not None)
            await send(message)

        await inner(scope, receive, observed)

    transport.app = watching
    try:
        response = client.post("/api/jobs", json={"reference": "COMMITTED", "title": "Role"})
    finally:
        transport.app = inner
    assert response.status_code == 201, response.text
    assert seen == [True]


def test_pay_can_be_changed_after_a_job_is_posted(http):
    client, _, data = http
    login(client, data)
    response = client.post(
        "/api/jobs",
        json={
            "reference": "PAY",
            "title": "Paid role",
            "salary_min": 50000,
            "salary_max": 60000,
            "salary_currency": "GBP",
            "salary_interval": "year",
        },
    )
    assert response.status_code == 201, response.text
    job = response.json()["job_id"]
    assert client.patch(f"/api/jobs/{job}", json={"status": "open"}).status_code == 200
    assert (
        client.post(f"/api/jobs/{job}/publish", json={"body_md": "Build software"}).status_code
        == 200
    )

    response = client.patch(
        f"/api/jobs/{job}",
        json={"salary_min": 55000, "salary_max": 70000, "salary_currency": "eur"},
    )
    assert response.status_code == 200, response.text
    detail = response.json()
    assert (detail["salary_min"], detail["salary_max"]) == (55000, 70000)
    assert (detail["salary_currency"], detail["salary_interval"]) == ("EUR", "year")
    # The public posting reads pay from the job, so the change is live at once.
    public = client.get(f"/api/careers/{data['slug']}/jobs/{job}").json()
    assert (public["salary_max"], public["salary_currency"]) == (70000, "EUR")

    # The row as it would end up is what gets checked, not just the fields sent.
    backwards = client.patch(f"/api/jobs/{job}", json={"salary_max": 40000})
    assert backwards.status_code == 422
    assert backwards.json()["detail"]["code"] == "salary_invalid"
    no_currency = client.patch(f"/api/jobs/{job}", json={"salary_currency": None})
    assert no_currency.status_code == 422
    fortnightly = client.patch(f"/api/jobs/{job}", json={"salary_interval": "fortnight"})
    assert fortnightly.status_code == 422
    assert client.get(f"/api/jobs/{job}").json()["salary_max"] == 70000

    cleared = client.patch(
        f"/api/jobs/{job}",
        json={
            "salary_min": None,
            "salary_max": None,
            "salary_currency": None,
            "salary_interval": None,
        },
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["salary_min"] is None and cleared.json()["salary_currency"] is None


def test_concurrent_duplicate_advances_record_one_decision(http):
    from concurrent.futures import ThreadPoolExecutor

    client, db, data = http
    application = apply(client, data)
    login(client, data)
    stage = db.execute(
        "select id from job_stage where job_id=%s order by position offset 1 limit 1",
        (data["job"],),
    ).fetchone()["id"]

    def advance():
        return client.post(
            f"/api/applications/{application}/advance", json={"to_stage_id": str(stage)}
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(advance), executor.submit(advance)]
        statuses = [f.result(timeout=10) for f in futures]
    assert sorted(statuses) == [200, 422]
    assert (
        db.execute(
            "select count(*) n from decision where application_id=%s", (application,)
        ).fetchone()["n"]
        == 2
    )


@pytest.mark.parametrize(
    "statement",
    [
        "update application set status='hired' where id=%s",
        "update application set current_stage_id=null where id=%s",
        "update application_stage_entry set exited_at=now() where application_id=%s",
    ],
)
def test_projections_refuse_direct_mutations(http, statement):
    client, db, data = http
    application = apply(client, data)
    with pytest.raises(psycopg.errors.RestrictViolation), db.transaction():
        db.execute("set local role ats_app")
        db.execute(
            "select set_config('ats.org_id',%s,true),set_config('ats.user_id',%s,true)",
            (str(data["org"]), str(data["user"])),
        )
        db.execute(statement, (application,))


@pytest.mark.parametrize(
    "change",
    [
        "update reason_code set is_active=false where id=%s",
        "update reason_code set requires_note=true where id=%s",
        "update reason_code set category='withdrawal' where id=%s",
    ],
)
def test_rejections_validate_reason_and_required_note(http, change):
    client, db, data = http
    application = apply(client, data)
    reason = db.execute(
        "select id from reason_code where org_id=%s and code='skills_gap'", (data["org"],)
    ).fetchone()["id"]
    db.execute(change, (reason,))
    login(client, data)
    response = client.post(
        f"/api/applications/{application}/reject", json={"reason_code_id": str(reason)}
    )
    assert response.status_code == 422, response.text
    assert (
        db.execute("select status from application where id=%s", (application,)).fetchone()[
            "status"
        ]
        == "active"
    )


def test_coordinator_assigned_recruiter_cannot_publish_job(http):
    """A job_team_member 'coordinator' assignment is scheduling support, not a
    mandate to manage the requisition, unlike 'recruiter' and 'hiring_manager'.
    """
    client, db, data = http
    db.execute("update job set created_by=null where id=%s", (data["job"],))
    db.execute("update membership set role='recruiter' where user_id=%s", (data["user"],))
    db.execute(
        "insert into job_team_member(org_id,job_id,user_id,role) values(%s,%s,%s,'coordinator')",
        (data["org"], data["job"], data["user"]),
    )
    login(client, data)
    assert client.get(f"/api/jobs/{data['job']}").status_code == 200
    assert (
        client.post(
            f"/api/jobs/{data['job']}/publish", json={"body_md": "Unauthorized change"}
        ).status_code
        == 403
    )
    assert client.post(f"/api/jobs/{data['job']}/unpublish").status_code == 403


def test_public_application_limit_applies_without_a_cv(http):
    """The throttle must catch a CV-less submission, not only an upload: an
    attacker who never attaches a file, changing the email each time, must not
    get unlimited applications.
    """
    client, _, data = http
    for i in range(10):
        response = client.post(
            f"/api/careers/{data['slug']}/jobs/{data['job']}/apply",
            json={
                "first_name": "Ada",
                "last_name": "Lovelace",
                "email": f"ada-throttle-{i}@example.test",
                "consent_to_processing": True,
            },
        )
        assert response.status_code == 200, response.text
    response = client.post(
        f"/api/careers/{data['slug']}/jobs/{data['job']}/apply",
        json={
            "first_name": "Ada",
            "last_name": "Lovelace",
            "email": "ada-throttle-11@example.test",
            "consent_to_processing": True,
        },
    )
    assert response.status_code == 429


def test_public_applicant_review_overrides_raw_parse(http):
    """What the applicant confirms on the review step is what gets stored, not
    the raw, unreviewed parse -- and it is marked candidate-confirmed so a
    recruiter can tell it apart from a machine's unread guess.
    """
    client, db, data = http
    draft = client.post(
        f"/api/careers/{data['slug']}/draft",
        files={
            "file": (
                "cv.txt",
                b"Ada Lovelace\nada@example.test\nEducation\nWrong School, 1999\n"
                b"Skills\nCOBOL\n",
                "text/plain",
            )
        },
    )
    assert draft.status_code == 201, draft.text
    application_response = client.post(
        f"/api/careers/{data['slug']}/jobs/{data['job']}/apply",
        json={
            "first_name": "Ada",
            "last_name": "Lovelace",
            "email": "ada-review@example.test",
            "consent_to_processing": True,
            "draft_token": draft.json()["draft_token"],
            "education": [{"institution": "Corrected University", "degree": "BSc"}],
            "skills": ["Python"],
        },
    )
    assert application_response.status_code == 200, application_response.text
    login(client, data)
    candidate = db.execute(
        "select candidate_id from application where id=%s",
        (application_response.json()["application_id"],),
    ).fetchone()["candidate_id"]
    profile = client.get(f"/api/candidates/{candidate}/profile").json()
    assert [e["institution"] for e in profile["education"]] == ["Corrected University"]
    assert profile["education"][0]["source"] == "candidate"
    assert profile["education"][0]["confirmed_at"] is not None
    assert {s["name"] for s in profile["skills"]} == {"Python"}
    assert profile["skills"][0]["source"] == "candidate"
    assert profile["skills"][0]["confirmed_at"] is not None


def test_create_candidate_requires_recruiter_role_and_rejects_duplicate_email(http):
    client, db, data = http
    login(client, data)
    created = client.post(
        "/api/candidates",
        json={"first_name": "Ada", "last_name": "Lovelace", "email": "ada-manual@example.test"},
    )
    assert created.status_code == 201, created.text
    candidate_id = created.json()["candidate"]["id"]

    duplicate = client.post(
        "/api/candidates",
        json={"first_name": "Ada", "last_name": "Again", "email": "ada-manual@example.test"},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["candidate_id"] == candidate_id

    # A membership role that cannot create a job cannot create a candidate
    # either, matching the candidate_create policy in migration 0024.
    db.execute("update membership set role='interviewer' where user_id=%s", (data["user"],))
    login(client, data)
    forbidden = client.post(
        "/api/candidates",
        json={"first_name": "Grace", "last_name": "Hopper", "email": "grace-manual@example.test"},
    )
    assert forbidden.status_code == 403


def test_create_candidate_stores_the_whole_person_and_blanks_stay_null(http):
    client, db, data = http
    login(client, data)
    created = client.post(
        "/api/candidates",
        json={
            "first_name": "Ada",
            "last_name": "Lovelace",
            "email": "ada-detailed@example.test",
            "phone": "+44 20 7946 0000",
            "preferred_name": "Ada",
            "headline": "Mathematician and first programmer",
            "current_title": "Analyst",
            "current_company": "Analytical Engines",
            "city": "London",
            # Blank rather than absent: a recruiter who tabbed past a field did
            # not mean to record an empty string.
            "region": "   ",
            "country_code": "GB",
        },
    )
    assert created.status_code == 201, created.text
    person = created.json()["candidate"]
    assert person["preferred_name"] == "Ada"
    assert person["headline"] == "Mathematician and first programmer"
    assert person["current_title"] == "Analyst"
    assert person["current_company"] == "Analytical Engines"
    assert person["city"] == "London"
    assert person["region"] is None
    assert person["country_code"] == "GB"
    assert [p["phone"] for p in created.json()["phones"]] == ["+44 20 7946 0000"]

    # The pattern is the same one PersonPatch enforces, so what can be created
    # here is exactly what can be edited afterwards.
    refused = client.post(
        "/api/candidates",
        json={
            "first_name": "Grace",
            "last_name": "Hopper",
            "email": "grace-detailed@example.test",
            "country_code": "United Kingdom",
        },
    )
    assert refused.status_code == 422, refused.text


def test_create_candidate_takes_profile_links_and_refuses_a_script_url(http):
    client, db, data = http
    login(client, data)
    created = client.post(
        "/api/candidates",
        json={
            "first_name": "Ada",
            "last_name": "Lovelace",
            "email": "ada-links@example.test",
            # As a recruiter would paste it, without the scheme.
            "linkedin_url": "linkedin.com/in/ada-lovelace",
            "github_url": "https://github.com/adalovelace",
        },
    )
    assert created.status_code == 201, created.text
    links = {row["kind"]: row["url"] for row in created.json()["links"]}
    assert links["linkedin"] == "https://linkedin.com/in/ada-lovelace"
    assert links["github"] == "https://github.com/adalovelace"

    # These end up in an href, so anything that is not http is refused rather
    # than stored. javascript:alert(1) carries no slashes, so a check for "://"
    # would prepend https:// and wave it through.
    for hostile in ("javascript:alert(1)", "JavaScript:alert(1)", "data:text/html,<script>"):
        refused = client.post(
            "/api/candidates",
            json={
                "first_name": "Grace",
                "last_name": "Hopper",
                "email": "grace-links@example.test",
                "linkedin_url": hostile,
            },
        )
        assert refused.status_code == 422, f"{hostile}: {refused.text}"
    assert (
        db.execute(
            "select count(*) as n from candidate_email where email=%s",
            ("grace-links@example.test",),
        ).fetchone()["n"]
        == 0
    )


def test_a_link_typed_on_creation_survives_the_resume_parse(http):
    """The parse inserts on conflict do nothing, so the typed URL is kept."""
    client, db, data = http
    login(client, data)
    created = client.post(
        "/api/candidates",
        json={
            "first_name": "Ada",
            "last_name": "Lovelace",
            "email": "ada-parse-links@example.test",
            "linkedin_url": "https://www.linkedin.com/in/ada-lovelace",
        },
    )
    assert created.status_code == 201, created.text
    candidate_id = created.json()["candidate"]["id"]

    resume = (
        "Ada Lovelace\n"
        "ada-parse-links@example.test\n"
        "https://www.linkedin.com/in/ada-lovelace\n"
        "github.com/adalovelace\n"
        "SKILLS\n"
        "Python\n"
    )
    uploaded = client.post(
        f"/api/candidates/{candidate_id}/resume",
        files={"file": ("cv.txt", resume.encode(), "text/plain")},
    )
    assert uploaded.status_code == 201, uploaded.text

    links = client.get(f"/api/candidates/{candidate_id}/profile").json()["links"]
    by_kind = {row["kind"]: row["url"] for row in links}
    # One linkedin row, not two: the resume carried the same URL.
    assert [row["kind"] for row in links].count("linkedin") == 1
    assert by_kind["linkedin"] == "https://www.linkedin.com/in/ada-lovelace"
    # And the scheme-less github link from the resume was read.
    assert by_kind["github"] == "https://github.com/adalovelace"


def test_candidate_notes_visibility_and_authorization(http):
    client, db, data = http
    application = apply(client, data)
    candidate = db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]

    login(client, data)
    team_note = client.post(
        f"/api/candidates/{candidate}/notes",
        json={"body_md": "Solid background.", "visibility": "team"},
    )
    assert team_note.status_code == 201, team_note.text
    private_note = client.post(
        f"/api/candidates/{candidate}/notes",
        json={"body_md": "My own reservation.", "visibility": "private"},
    )
    assert private_note.status_code == 201, private_note.text

    mine = client.get(f"/api/candidates/{candidate}/notes").json()
    assert {n["body_md"] for n in mine} == {"Solid background.", "My own reservation."}

    # Assigned to the job, so they can see the candidate: the team note, but
    # not the other recruiter's private one.
    second = add_member(db, data["org"], "recruiter", "second@example.test")
    db.execute(
        "insert into job_team_member(org_id,job_id,user_id,role) values(%s,%s,%s,'recruiter')",
        (data["org"], data["job"], second),
    )
    client.post("/api/auth/login", json={"email": "second@example.test", "password": PASSWORD})
    as_second = client.get(f"/api/candidates/{candidate}/notes")
    assert as_second.status_code == 200
    assert {n["body_md"] for n in as_second.json()} == {"Solid background."}

    # Not assigned to the job and did not create the candidate: no access to
    # the candidate at all, so the notes endpoint refuses rather than
    # returning an empty list.
    add_member(db, data["org"], "recruiter", "third@example.test")
    client.post("/api/auth/login", json={"email": "third@example.test", "password": PASSWORD})
    denied = client.get(f"/api/candidates/{candidate}/notes")
    assert denied.status_code == 403


def test_document_download_requires_candidate_access(http):
    client, db, data = http
    draft = client.post(
        f"/api/careers/{data['slug']}/draft",
        files={"file": ("cv.txt", b"Ada Lovelace\nada@example.test\n", "text/plain")},
    )
    assert draft.status_code == 201, draft.text
    application = apply(client, data, draft.json()["draft_token"])
    candidate = db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]
    document_id = db.execute(
        "select id from document where candidate_id=%s", (candidate,)
    ).fetchone()["id"]

    login(client, data)
    ok = client.get(f"/api/candidates/{candidate}/documents/{document_id}/download")
    assert ok.status_code == 200
    assert ok.content == b"Ada Lovelace\nada@example.test\n"
    assert "cv.txt" in ok.headers["content-disposition"]

    add_member(db, data["org"], "recruiter", "outsider@example.test")
    client.post("/api/auth/login", json={"email": "outsider@example.test", "password": PASSWORD})
    denied = client.get(f"/api/candidates/{candidate}/documents/{document_id}/download")
    assert denied.status_code == 404


def test_send_message_creates_thread_and_scopes_to_candidate_access(http):
    client, db, data = http
    application = apply(client, data)
    candidate = db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]

    login(client, data)
    sent = client.post(
        f"/api/candidates/{candidate}/messages",
        json={
            "to": ["ada@example.test"],
            "subject": "Next steps",
            "body_text": "Great to meet you.",
        },
    )
    assert sent.status_code == 201, sent.text
    assert sent.json()["status"] == "queued"
    assert sent.json()["sent_at"] is None
    assert sent.json()["from_address"] == data["email"]

    # A second message lands on the same thread rather than starting another.
    client.post(
        f"/api/candidates/{candidate}/messages",
        json={"to": ["ada@example.test"], "body_text": "Following up."},
    )
    thread = client.get(f"/api/candidates/{candidate}/messages").json()
    assert [m["body_text"] for m in thread] == ["Great to meet you.", "Following up."]
    assert (
        db.execute("select count(*) n from conversation where candidate_id=%s", (candidate,))
        .fetchone()["n"]
        == 1
    )

    # Assigned to the job, so can read and send.
    second = add_member(db, data["org"], "recruiter", "second-msg@example.test")
    db.execute(
        "insert into job_team_member(org_id,job_id,user_id,role) values(%s,%s,%s,'recruiter')",
        (data["org"], data["job"], second),
    )
    client.post(
        "/api/auth/login", json={"email": "second-msg@example.test", "password": PASSWORD}
    )
    assert client.get(f"/api/candidates/{candidate}/messages").status_code == 200
    assert (
        client.post(
            f"/api/candidates/{candidate}/messages",
            json={"to": ["ada@example.test"], "body_text": "From the second recruiter."},
        ).status_code
        == 201
    )

    # Not assigned to the job and did not create the candidate: no access.
    add_member(db, data["org"], "recruiter", "outsider-msg@example.test")
    client.post(
        "/api/auth/login", json={"email": "outsider-msg@example.test", "password": PASSWORD}
    )
    assert client.get(f"/api/candidates/{candidate}/messages").status_code == 403


def test_view_only_team_member_can_read_but_not_send(http):
    from test_overview import book

    client, db, data = http
    application = apply(client, data)
    candidate = db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]

    db.execute("update membership set role='interviewer' where user_id=%s", (data["user"],))
    book(db, data, application, data["user"], when="1 day")
    login(client, data)
    assert client.get(f"/api/candidates/{candidate}/messages").status_code == 200
    assert (
        client.post(
            f"/api/candidates/{candidate}/messages",
            json={"to": ["ada@example.test"], "body_text": "Should be refused."},
        ).status_code
        == 403
    )


def test_org_defaults_seed_a_scorecard_template(http):
    client, db, data = http
    template = db.execute(
        "select id from scorecard_template where org_id=%s and name='General interview feedback'",
        (data["org"],),
    ).fetchone()
    assert template is not None
    attributes = db.execute(
        "select name from scorecard_attribute where template_id=%s order by position",
        (template["id"],),
    ).fetchall()
    assert [a["name"] for a in attributes] == [
        "Role competency",
        "Communication",
        "Culture add",
    ]


def test_schedule_interview_and_view_only_can_submit_scorecard(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)

    interviewer = add_member(db, data["org"], "recruiter", "interviewer-1@example.test")

    scheduled = client.post(
        f"/api/applications/{application}/interviews",
        json={
            "kind": "phone_screen",
            "title": "Recruiter screen",
            "scheduled_start": "2026-10-01T15:00:00Z",
            "scheduled_end": "2026-10-01T15:30:00Z",
            "participant_user_ids": [str(interviewer)],
        },
    )
    assert scheduled.status_code == 201, scheduled.text
    interviews = scheduled.json()
    assert len(interviews) == 1
    interview = interviews[0]
    assert interview["status"] == "scheduled"
    assert [p["user_id"] for p in interview["participants"]] == [str(interviewer)]
    interview_id = interview["id"]

    # Booking put them on the job's team as an interviewer (0084): view-only, so
    # they can read the interview and submit a scorecard, but cannot schedule one.
    assert db.execute(
        "select role::text as role from job_team_member where job_id=%s and user_id=%s",
        (data["job"], interviewer),
    ).fetchall() == [{"role": "interviewer"}]
    client.post(
        "/api/auth/login", json={"email": "interviewer-1@example.test", "password": PASSWORD}
    )
    assert (
        client.get(f"/api/applications/{application}/interviews").status_code == 200
    )
    assert (
        client.post(
            f"/api/applications/{application}/interviews",
            json={"kind": "onsite", "title": "Should be refused"},
        ).status_code
        == 403
    )

    attrs = client.get(
        f"/api/applications/{application}/interviews/{interview_id}/scorecard-attributes"
    )
    assert attrs.status_code == 200, attrs.text
    attribute_ids = [a["id"] for a in attrs.json()]
    assert len(attribute_ids) == 3

    submitted = client.post(
        f"/api/applications/{application}/interviews/{interview_id}/scorecard",
        json={
            "overall": "yes",
            "summary": "Solid fundamentals.",
            "responses": [
                {"attribute_id": attribute_ids[0], "rating": 4, "note": "Excellent"},
                {"attribute_id": attribute_ids[1], "rating": 3},
                {"attribute_id": attribute_ids[2], "rating": 3},
            ],
        },
    )
    assert submitted.status_code == 201, submitted.text
    assert submitted.json()["submitted_by_name"] is not None
    assert len(submitted.json()["responses"]) == 3

    # One scorecard per interviewer per interview.
    again = client.post(
        f"/api/applications/{application}/interviews/{interview_id}/scorecard",
        json={"overall": "yes", "summary": "Retry", "responses": []},
    )
    assert again.status_code == 409

    login(client, data)
    reread = client.get(f"/api/applications/{application}/interviews").json()
    assert len(reread[0]["scorecards"]) == 1
    assert reread[0]["scorecards"][0]["overall"] == "yes"


def test_interview_reschedule_marks_status_and_reset_participants(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)

    created = client.post(
        f"/api/applications/{application}/interviews",
        json={"kind": "technical", "title": "Pairing exercise"},
    ).json()[0]
    assert created["status"] == "unscheduled"

    patched = client.patch(
        f"/api/applications/{application}/interviews/{created['id']}",
        json={"scheduled_start": "2026-10-05T10:00:00Z"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()[0]["status"] == "scheduled"

    cancelled = client.patch(
        f"/api/applications/{application}/interviews/{created['id']}",
        json={"status": "cancelled", "cancelled_reason": "Candidate withdrew."},
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()[0]["status"] == "cancelled"
    assert cancelled.json()[0]["cancelled_reason"] == "Candidate withdrew."


def test_members_lists_active_org_users(http):
    client, db, data = http
    login(client, data)
    response = client.get("/api/members")
    assert response.status_code == 200, response.text
    emails = {m["email"] for m in response.json()}
    assert data["email"] in emails


def test_recruiter_sets_job_locations_and_careers_page_carries_job_posting(http):
    client, db, data = http
    # A recruiter, not an administrator: locations are admin-configured, and
    # saying where their own job is must not need one.
    email = "recruiter-" + data["slug"] + "@example.test"
    add_member(db, data["org"], "recruiter", email)
    response = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text

    created = client.post(
        "/api/jobs",
        json={
            "reference": "ENG-2",
            "title": "Platform Engineer",
            "salary_min": 60000,
            "salary_max": 75000,
            "salary_currency": "gbp",
            "salary_interval": "year",
            "locations": [{"city": " London ", "region": "", "country_code": "gb"}],
        },
    )
    assert created.status_code == 201, created.text
    job = created.json()
    assert job["locations"] == [{"city": "London", "region": None, "country_code": "GB"}]

    assert client.patch(f"/api/jobs/{job['job_id']}", json={"status": "open"}).status_code == 200
    published = client.post(
        f"/api/jobs/{job['job_id']}/publish",
        json={"body_md": "Run the platform <for> us.\n\nApply below."},
    )
    assert published.status_code == 200, published.text

    detail = client.get(f"/api/careers/{data['slug']}/jobs/{job['job_id']}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["locations"] == [
        {"name": "London, GB", "city": "London", "region": None, "country_code": "GB"}
    ]
    markup = body["structured_data"]
    assert markup["@type"] == "JobPosting"
    assert markup["title"] == "Platform Engineer"
    assert markup["description"] == "<p>Run the platform &lt;for&gt; us.</p><p>Apply below.</p>"
    assert markup["hiringOrganization"]["name"] == "Test"
    assert markup["identifier"]["value"] == "ENG-2"
    assert markup["datePosted"]
    assert markup["jobLocation"][0]["address"] == {
        "@type": "PostalAddress",
        "addressLocality": "London",
        "addressCountry": "GB",
    }
    assert markup["baseSalary"]["value"]["minValue"] == 60000
    assert markup["baseSalary"]["value"]["unitText"] == "YEAR"

    listed = client.get(f"/api/careers/{data['slug']}/jobs").json()["jobs"]
    assert {"name": "London, GB", "city": "London", "region": None, "country_code": "GB"} in [
        place for row in listed for place in row["locations"]
    ]


def test_remote_job_lists_countries_and_places_are_reused(http):
    client, db, data = http
    login(client, data)
    first = client.post(
        "/api/jobs",
        json={"reference": "ENG-3", "title": "Engineer", "locations": [{"country_code": "DE"}]},
    ).json()
    job = first["job_id"]
    client.patch(f"/api/jobs/{job}", json={"status": "open"})
    client.post(f"/api/jobs/{job}/publish", json={"body_md": "Build things."})

    response = client.patch(
        f"/api/jobs/{job}",
        json={"is_remote": True, "locations": [{"country_code": "fr"}, {"country_code": "DE"}]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["is_remote"] is True
    assert {p["country_code"] for p in response.json()["locations"]} == {"DE", "FR"}

    markup = client.get(f"/api/careers/{data['slug']}/jobs/{job}").json()["structured_data"]
    assert markup["jobLocationType"] == "TELECOMMUTE"
    assert markup["applicantLocationRequirements"] == [
        {"@type": "Country", "name": "DE"},
        {"@type": "Country", "name": "FR"},
    ]
    assert "jobLocation" not in markup

    # A second job in Germany uses the same saved place rather than a copy.
    client.post(
        "/api/jobs",
        json={"reference": "ENG-4", "title": "Engineer", "locations": [{"country_code": "de"}]},
    )
    assert (
        db.execute(
            "select count(*) n from location where org_id=%s and country_code='DE'",
            (data["org"],),
        ).fetchone()["n"]
        == 1
    )

    # Leaving locations out of a patch keeps them; an empty list removes them,
    # and with no country left Google gets no markup rather than a bad one.
    kept = client.patch(f"/api/jobs/{job}", json={"openings": 2}).json()
    assert len(kept["locations"]) == 2
    cleared = client.patch(f"/api/jobs/{job}", json={"locations": []})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["locations"] == []
    detail = client.get(f"/api/careers/{data['slug']}/jobs/{job}").json()
    assert detail["locations"] == []
    assert detail["structured_data"] is None


@pytest.mark.parametrize(
    "place", [{"country_code": "GBR"}, {"city": "London"}, {"country_code": "1A"}]
)
def test_location_without_a_valid_country_is_refused(http, place):
    client, _, data = http
    login(client, data)
    response = client.patch(f"/api/jobs/{data['job']}", json={"locations": [place]})
    assert response.status_code == 422


def test_location_name_taken_by_different_place_is_a_conflict(http):
    client, db, data = http
    db.execute(
        "insert into location(org_id,name,country_code) values(%s,'London, GB','GB')",
        (data["org"],),
    )
    login(client, data)
    response = client.patch(
        f"/api/jobs/{data['job']}",
        json={"locations": [{"city": "London", "country_code": "GB"}]},
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "location_conflict"


def test_interviewer_cannot_set_job_locations(http):
    client, db, data = http
    email = "interviewer-" + data["slug"] + "@example.test"
    user = add_member(db, data["org"], "interviewer", email)
    db.execute(
        "insert into job_team_member(org_id,job_id,user_id,role) values(%s,%s,%s,'interviewer')",
        (data["org"], data["job"], user),
    )
    client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    response = client.patch(
        f"/api/jobs/{data['job']}", json={"locations": [{"country_code": "GB"}]}
    )
    assert response.status_code == 403
    assert (
        db.execute("select count(*) n from job_location where job_id=%s", (data["job"],))
        .fetchone()["n"]
        == 0
    )
