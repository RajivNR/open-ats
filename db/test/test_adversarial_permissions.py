"""Attack resource IDs and live permissions through HTTP and the application role."""

from __future__ import annotations

import uuid

import psycopg
import pytest
from test_candidate_portal import enter_portal
from test_document_viewing import uploaded
from test_http import add_member, login
from test_http import http as http
from test_integrations import bearer, issue


@pytest.fixture
def tenants(http):
    client, db, first = http
    slug = "adversary-" + uuid.uuid4().hex[:10]
    other_org = db.execute(
        "insert into organization(name,slug) values('Other organization',%s) returning id",
        (slug,),
    ).fetchone()["id"]
    email = slug + "@example.test"
    other_user = add_member(db, other_org, "admin", email)
    db.execute("select install_org_defaults(%s)", (other_org,))
    other_job = db.execute(
        "insert into job(org_id,reference,title,status,created_by)"
        " values(%s,'OTHER','Private organization role','open',%s) returning id",
        (other_org, other_user),
    ).fetchone()["id"]
    db.execute(
        "insert into job_posting(org_id,job_id,channel_id,title,body_md,status)"
        " select %s,%s,id,'Other role','Invented data','published'"
        " from posting_channel where org_id=%s",
        (other_org, other_job, other_org),
    )
    second = {"org": other_org, "user": other_user, "job": other_job, "slug": slug, "email": email}
    for tenant in (first, second):
        tenant["candidate"], tenant["document"] = uploaded(client, db, tenant)
        tenant["application"] = db.execute(
            "select id from application where candidate_id=%s", (tenant["candidate"],)
        ).fetchone()["id"]
        tenant["stage"] = db.execute(
            "select id from job_stage where job_id=%s order by position offset 1 limit 1",
            (tenant["job"],),
        ).fetchone()["id"]
    return client, db, first, second


@pytest.mark.parametrize(
    "credential",
    ["owner", "admin", "recruiter", "hiring_manager", "interviewer", "limited", "api_key"],
)
def test_foreign_ids_cannot_read_or_change_another_organization(tenants, credential):
    client, db, own, other = tenants
    if credential != "api_key":
        db.execute("update membership set role=%s where user_id=%s", (credential, own["user"]))
        if credential not in ("owner", "admin"):
            db.execute(
                "insert into job_team_member(org_id,job_id,user_id,role)"
                " values(%s,%s,%s,'observer')",
                (own["org"], own["job"], own["user"]),
            )
    login(client, own)
    headers = {}
    if credential == "api_key":
        key = issue(client, "Adversarial writer")
        client.cookies.clear()
        headers = bearer(key["token"])
    # A positive control proves refusals are authorization, not a broken login.
    assert (
        client.get(f"/api/candidates/{own['candidate']}/profile", headers=headers).status_code
        == 200
    )
    for path in (
        f"/api/jobs/{other['job']}",
        f"/api/jobs/{other['job']}/board",
        f"/api/jobs/{other['job']}/applications",
        f"/api/candidates/{other['candidate']}/profile",
        f"/api/candidates/{other['candidate']}/notes",
        f"/api/candidates/{other['candidate']}/documents/{other['document']}/download",
        f"/api/applications/{other['application']}/interviews",
        f"/api/candidates/{own['candidate']}/documents/{other['document']}/download",
        f"/api/candidates/{other['candidate']}/documents/{own['document']}/download",
    ):
        response = client.get(path, headers=headers)
        assert response.status_code in (403, 404), (credential, path, response.text)

    attempts = (
        (
            "PATCH",
            f"/api/candidates/{other['candidate']}/person",
            {"first_name": "Stolen", "last_name": "Identity"},
        ),
        ("POST", f"/api/candidates/{other['candidate']}/notes", {"body_md": "Unauthorized note"}),
        (
            "POST",
            f"/api/applications/{other['application']}/advance",
            {"to_stage_id": str(other["stage"])},
        ),
    )
    before = db.execute(
        "select count(*) as n from decision where application_id=%s", (other["application"],)
    ).fetchone()["n"]
    for method, path, body in attempts:
        response = client.request(method, path, json=body, headers=headers)
        assert response.status_code in (403, 404), (credential, path, response.text)
    assert (
        db.execute(
            "select first_name from candidate where id=%s", (other["candidate"],)
        ).fetchone()["first_name"]
        == "Ada"
    )
    assert (
        db.execute(
            "select count(*) as n from decision where application_id=%s", (other["application"],)
        ).fetchone()["n"]
        == before
    )


def test_spoofed_tenant_headers_and_cross_tenant_body_references_do_not_grant_access(tenants):
    client, db, own, other = tenants
    login(client, own)
    headers = {"X-Org-ID": str(other["org"]), "X-User-ID": str(other["user"])}
    assert (
        client.get(f"/api/candidates/{own['candidate']}/profile", headers=headers).status_code
        == 200
    )
    assert (
        client.get(f"/api/candidates/{other['candidate']}/profile", headers=headers).status_code
        == 404
    )
    before = db.execute(
        "select current_stage_id from application where id=%s", (own["application"],)
    ).fetchone()
    refused = client.post(
        f"/api/applications/{own['application']}/advance",
        json={"to_stage_id": str(other["stage"])},
    )
    assert refused.status_code == 422, refused.text
    assert (
        db.execute(
            "select current_stage_id from application where id=%s", (own["application"],)
        ).fetchone()
        == before
    )
    refused = client.post(
        f"/api/jobs/{own['job']}/team",
        json={"user_id": str(other["user"]), "role": "recruiter"},
    )
    assert refused.status_code == 422, refused.text
    assert not db.execute(
        "select 1 from job_team_member where job_id=%s and user_id=%s",
        (own["job"], other["user"]),
    ).fetchone()


def test_database_role_blocks_foreign_rows_even_with_valid_resource_ids(tenants):
    _, db, own, other = tenants
    with db.transaction():
        db.execute("set local role ats_app")
        db.execute(
            "select set_config('ats.org_id',%s,true),set_config('ats.user_id',%s,true)",
            (str(own["org"]), str(own["user"])),
        )
        assert db.execute("select id from candidate where id=%s", (own["candidate"],)).fetchone()
        for table, key in (
            ("candidate", "candidate"),
            ("document", "document"),
            ("job", "job"),
            ("application", "application"),
        ):
            assert not db.execute(f"select id from {table} where id=%s", (other[key],)).fetchall()
        changed = db.execute(
            "update candidate set current_company='Taken' where id=%s returning id",
            (other["candidate"],),
        ).fetchall()
        assert changed == []
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            db.execute(
                "insert into candidate_email(org_id,candidate_id,email) values(%s,%s,%s)",
                (own["org"], other["candidate"], "stolen@example.test"),
            )


def test_a_decision_cannot_name_another_organizations_application(tenants):
    """The guarantee that outlives validate_decision() reading as its owner (0149).

    The checks inside that trigger read the application rather than the
    caller's view of it, so that a caller who may not decide is told so
    instead of being told the row is in another organization. The row being
    readable to the trigger is exactly why the organization it names must
    still be checked against the decision's own, and here it is, from the
    application role that every request runs as.
    """
    _, db, own, other = tenants
    with db.transaction():
        db.execute("set local role ats_app")
        db.execute(
            "select set_config('ats.org_id',%s,true),set_config('ats.user_id',%s,true)",
            (str(own["org"]), str(own["user"])),
        )
        # Another organization's application, under this organization's banner.
        with pytest.raises(
            psycopg.errors.RestrictViolation, match="outside this organization"
        ), db.transaction():
            db.execute(
                "insert into decision (org_id, application_id, decision_type, to_stage_id,"
                " actor_kind, actor_user_id) values (%s,%s,'advance',%s,'user',%s)",
                (own["org"], other["application"], own["stage"], own["user"]),
            )
        # And under its own, which tenant isolation refuses before anything else.
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            db.execute(
                "insert into decision (org_id, application_id, decision_type, to_stage_id,"
                " actor_kind, actor_user_id) values (%s,%s,'advance',%s,'user',%s)",
                (other["org"], other["application"], other["stage"], own["user"]),
            )


@pytest.mark.parametrize(
    "team_role", ["recruiter", "hiring_manager", "coordinator", "interviewer", "observer"]
)
def test_visible_job_does_not_imply_management_or_self_promotion(tenants, team_role):
    client, db, own, _ = tenants
    db.execute("update membership set role='recruiter' where user_id=%s", (own["user"],))
    db.execute("update job set created_by=null where id=%s", (own["job"],))
    db.execute(
        "insert into job_team_member(org_id,job_id,user_id,role) values(%s,%s,%s,%s)",
        (own["org"], own["job"], own["user"], team_role),
    )
    login(client, own)
    readable = team_role != "interviewer"
    assert client.get(f"/api/candidates/{own['candidate']}/profile").status_code == (
        200 if readable else 404
    )
    assert client.get(
        f"/api/candidates/{own['candidate']}/documents/{own['document']}/download"
    ).status_code == (200 if readable else 404)
    editable = team_role in ("recruiter", "hiring_manager")
    changed = client.patch(
        f"/api/candidates/{own['candidate']}/person",
        json={"first_name": "Reviewed", "last_name": "Lovelace"},
    )
    assert changed.status_code == (200 if editable else 403), changed.text
    promoted = client.post(
        f"/api/jobs/{own['job']}/team",
        json={"user_id": str(own["user"]), "role": "recruiter"},
    )
    assert promoted.status_code == (200 if editable else 403), promoted.text
    if not editable:
        assert (
            db.execute(
                "select first_name from candidate where id=%s", (own["candidate"],)
            ).fetchone()["first_name"]
            == "Ada"
        )
        assert db.execute(
            "select role::text from job_team_member where job_id=%s and user_id=%s",
            (own["job"], own["user"]),
        ).fetchall() == [{"role": team_role}]


def test_existing_session_loses_permissions_after_demotion_and_deactivation(tenants):
    client, db, own, _ = tenants
    login(client, own)
    assert client.get("/api/settings").status_code == 200
    db.execute("update membership set role='limited' where user_id=%s", (own["user"],))
    assert client.get("/api/settings").status_code == 403
    assert client.get(f"/api/candidates/{own['candidate']}/profile").status_code == 404
    db.execute("update membership set is_active=false where user_id=%s", (own["user"],))
    assert client.get("/api/auth/me").status_code == 401
    assert client.get(f"/api/candidates/{own['candidate']}/profile").status_code == 401


def test_removing_job_access_takes_effect_without_signing_out(tenants):
    client, db, own, _ = tenants
    db.execute("update membership set role='recruiter' where user_id=%s", (own["user"],))
    db.execute("update job set created_by=null where id=%s", (own["job"],))
    db.execute(
        "insert into job_team_member(org_id,job_id,user_id,role) values(%s,%s,%s,'observer')",
        (own["org"], own["job"], own["user"]),
    )
    login(client, own)
    assert client.get(f"/api/candidates/{own['candidate']}/profile").status_code == 200
    db.execute("delete from job_team_member where job_id=%s", (own["job"],))
    assert client.get("/api/auth/me").status_code == 200
    assert client.get(f"/api/candidates/{own['candidate']}/profile").status_code == 404
    assert (
        client.get(
            f"/api/candidates/{own['candidate']}/documents/{own['document']}/download"
        ).status_code
        == 404
    )


def test_portal_session_cannot_cross_organizations_with_the_same_email(tenants):
    client, db, own, other = tenants
    overview, _ = enter_portal(client, db, own, "ada@example.test")
    assert [row["application_id"] for row in overview["applications"]] == [str(own["application"])]
    reason = db.execute(
        "select id from reason_code where org_id=%s and category='withdrawal'"
        " and not requires_note limit 1",
        (own["org"],),
    ).fetchone()["id"]
    refused = client.post(
        f"/api/portal/applications/{other['application']}/withdraw",
        json={"reason_code_id": str(reason)},
    )
    assert refused.status_code == 404, refused.text
    assert (
        db.execute(
            "select status from application where id=%s", (other["application"],)
        ).fetchone()["status"]
        == "active"
    )
    assert client.get(f"/api/candidates/{other['candidate']}/profile").status_code == 401
    assert (
        client.get(
            f"/api/candidates/{other['candidate']}/documents/{other['document']}/download"
        ).status_code
        == 401
    )
