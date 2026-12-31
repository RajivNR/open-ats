"""Organization resources and explicit team access management."""

from __future__ import annotations

import secrets
import uuid
from typing import Annotated, Any, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException, status
from psycopg.rows import DictRow
from pydantic import BaseModel, Field

from ats.api.deps import Caller, Tx, require_role
from ats.api.routers.candidates import NewCandidate
from ats.config import settings
from ats.core import access_rules, two_factor
from ats.core.auth import SessionContext, token_hash
from ats.core.email_config import mail_status, site_address

Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]
router = APIRouter(tags=["administration"])
Role = Literal["admin", "recruiter", "hiring_manager", "interviewer", "limited"]


@router.get("/settings")
async def get_settings(conn: Tx, caller: Caller, admin: Admin) -> dict[str, Any]:
    org = await (
        await conn.execute(
            "select name,slug,primary_locale,primary_timezone,careers_intro,brand_color,logo_url"
            " from organization where id=%s",
            (caller.org_id,),
        )
    ).fetchone()
    source, _ = await mail_status(conn)
    result: dict[str, Any] = {
        "organization": org,
        "email_backend": "smtp" if source else "disabled",
    }
    for table in (
        "department",
        "location",
        "candidate_source",
        "email_template",
        "reason_code",
        "scorecard_template",
    ):
        # Settings shows the shared templates; personal ones are their authors' (0097).
        only = " where owner_id is null" if table == "email_template" else ""
        result[table] = await (
            await conn.execute(f"select * from {table}{only} order by created_at")
        ).fetchall()
    return result


class OrgSettings(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    primary_timezone: str = Field(default="UTC", min_length=1, max_length=100)
    # Left out, it stays as it is. Nothing reads it yet, so the app no longer asks.
    primary_locale: str | None = Field(default=None, min_length=2, max_length=20)


@router.put("/settings/organization")
async def update_organization(
    body: OrgSettings, conn: Tx, caller: Caller, admin: Admin
) -> dict[str, str]:
    # Reports, due dates and quiet hours hand this zone to PostgreSQL, so it has
    # to be one PostgreSQL knows: a typo would break them, not just look odd.
    known = await (
        await conn.execute(
            "select 1 from pg_timezone_names where name = %s", (body.primary_timezone,)
        )
    ).fetchone()
    if not known:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"{body.primary_timezone!r} is not a time zone. Choose one such as Asia/Kolkata"
            " or Europe/London.",
        )
    await conn.execute(
        "update organization set name=%s,primary_timezone=%s,"
        "primary_locale=coalesce(%s,primary_locale) where id=%s",
        (body.name, body.primary_timezone, body.primary_locale, caller.org_id),
    )
    return {"status": "saved"}


class ReferenceData(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    is_active: bool = True
    kind: str | None = None
    # Departments only: the one this sits inside, or null for a top-level
    # department. An access role scoped to a department covers the jobs of
    # everything under it (access_role_jobs, 0132), which is what this is for.
    # Sent as null to take a department back out to the top level, so "left
    # out" and "cleared" have to mean different things: see `edit_reference`.
    parent_id: uuid.UUID | None = None


ReferenceKind = Literal["department", "location", "candidate_source"]

_REFERENCE_NOUN = {"department": "department", "location": "location", "candidate_source": "source"}


async def _same_name(
    conn: Tx, kind: ReferenceKind, name: str, other_than: uuid.UUID | None = None
) -> None:
    """Refuse a name that differs from an existing one only in case or spacing.

    The table's unique constraint is exact, so "engineering" would sit beside
    "Engineering" and every picker would offer both. The job form already folds
    case when it names a department (jobs.py), and Settings agrees with it.
    """
    clash = await (
        await conn.execute(
            f"select name from {kind} where lower(name) = lower(%s) and id is distinct from %s"
            " limit 1",
            (name, other_than),
        )
    ).fetchone()
    if clash is not None:
        raise HTTPException(
            409, f"There is already a {_REFERENCE_NOUN[kind]} called “{clash['name']}”."
        )


@router.post("/settings/reference/{kind}", status_code=201)
async def add_reference(
    kind: ReferenceKind, body: ReferenceData, conn: Tx, caller: Caller, admin: Admin
) -> DictRow:
    body.name = body.name.strip()
    if not body.name:
        raise HTTPException(422, "A name is required.")
    await _same_name(conn, kind, body.name)
    try:
        if kind == "candidate_source":
            if body.kind not in {
                "inbound",
                "referral",
                "sourced",
                "agency",
                "event",
                "job_board",
                "internal",
                "import",
            }:
                raise HTTPException(422, "Choose a valid source kind.")
            row = await (
                await conn.execute(
                    "insert into candidate_source(org_id,name,kind,is_active)"
                    " values(%s,%s,%s,%s) returning *",
                    (caller.org_id, body.name, body.kind, body.is_active),
                )
            ).fetchone()
        elif kind == "department":
            row = await (
                await conn.execute(
                    "insert into department(org_id,name,is_active,parent_id)"
                    " values(%s,%s,%s,%s) returning *",
                    (caller.org_id, body.name, body.is_active, body.parent_id),
                )
            ).fetchone()
        else:
            row = await (
                await conn.execute(
                    f"insert into {kind}(org_id,name,is_active) values(%s,%s,%s) returning *",
                    (caller.org_id, body.name, body.is_active),
                )
            ).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "A reference entry with that name already exists.") from None
    except psycopg.errors.RestrictViolation as refused:
        raise HTTPException(422, _tree_reason(refused)) from None
    except psycopg.errors.ForeignKeyViolation:
        raise HTTPException(404, "No such department to sit inside.") from None
    assert row
    return row


def _tree_reason(refused: Exception) -> str:
    """The database's own words for a department tree it will not accept."""
    message = str(refused).splitlines()[0].strip()
    return message if message else "That would not make a department tree."


@router.put("/settings/reference/{kind}/{row_id}")
async def edit_reference(
    kind: ReferenceKind,
    row_id: uuid.UUID,
    body: ReferenceData,
    conn: Tx,
    caller: Caller,
    admin: Admin,
) -> dict[str, str]:
    # Leaving `parent_id` out keeps the department where it is; sending it as
    # null takes it back to the top level. Without that distinction, switching
    # a sub-department off -- which sends only the name and whether it is
    # active -- would quietly take it out of its parent as well.
    moving = kind == "department" and "parent_id" in body.model_fields_set
    body.name = body.name.strip()
    if not body.name:
        raise HTTPException(422, "A name is required.")
    await _same_name(conn, kind, body.name, other_than=row_id)
    try:
        if moving:
            row = await (
                await conn.execute(
                    "update department set name=%s,is_active=%s,parent_id=%s"
                    " where id=%s returning id",
                    (body.name, body.is_active, body.parent_id, row_id),
                )
            ).fetchone()
        else:
            row = await (
                await conn.execute(
                    f"update {kind} set name=%s,is_active=%s where id=%s returning id",
                    (body.name, body.is_active, row_id),
                )
            ).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "A reference entry with that name already exists.") from None
    except psycopg.errors.RestrictViolation as refused:
        raise HTTPException(422, _tree_reason(refused)) from None
    except psycopg.errors.ForeignKeyViolation:
        raise HTTPException(404, "No such department to sit inside.") from None
    if not row:
        raise HTTPException(404, "No such entry.")
    return {"status": "saved"}


class Template(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    subject: str = Field(min_length=1, max_length=300)
    body_md: str = Field(min_length=1, max_length=20000)
    kind: Literal[
        "acknowledgement",
        "rejection",
        "interview_invite",
        "offer",
        "nudge",
        "ai_disclosure",
        "other",
    ] = "other"
    is_active: bool = True
    # The kind of stage it is for, offered first there (0097).
    stage_kind: (
        Literal["lead", "applied", "review", "screen", "assessment", "interview", "offer", "hired"]
        | None
    ) = None


@router.get("/email-templates")
async def templates(conn: Tx, caller: Caller) -> list[DictRow]:
    """The shared templates and the caller's own, their own first (0097)."""
    return list(
        await (
            await conn.execute(
                "select id,name,subject,body_md,kind::text as kind,stage_kind::text as stage_kind,"
                " owner_id is not null as personal from email_template"
                " where is_active order by owner_id is null, name"
            )
        ).fetchall()
    )


@router.get("/email-status")
async def email_status(conn: Tx, caller: Caller) -> dict[str, str | bool | None]:
    """Whether email leaves, and if not, why: the one place the interface asks."""
    source, problem = await mail_status(conn)
    return {
        "backend": "smtp" if source else "disabled",
        "incoming": settings().inbound_email_backend,
        "ready": problem is None,
        "problem": problem,
    }


class Notifications(BaseModel):
    # Email me when something is waiting on me: a follow-up, an approval,
    # feedback owed. See migration 0072.
    email: bool
    # Each morning, who applied to my jobs the day before (0114). Left as it
    # is when not sent.
    applicant_digest: bool | None = None


async def _notifications(conn: Tx) -> Notifications:
    row = await (
        await conn.execute(
            "select email_notifications, applicant_digest from app_user"
            " where id=current_user_id()"
        )
    ).fetchone()
    return Notifications(
        email=bool(row and row["email_notifications"]),
        applicant_digest=bool(row and row["applicant_digest"]),
    )


@router.get("/account/notifications", response_model=Notifications)
async def my_notifications(conn: Tx, caller: Caller) -> Notifications:
    return await _notifications(conn)


@router.put("/account/notifications", response_model=Notifications)
async def set_my_notifications(body: Notifications, conn: Tx, caller: Caller) -> Notifications:
    await conn.execute("select set_email_notifications(%s)", (body.email,))
    if body.applicant_digest is not None:
        await conn.execute("select set_applicant_digest(%s)", (body.applicant_digest,))
    return await _notifications(conn)


@router.post("/settings/email-templates", status_code=201)
async def create_template(body: Template, conn: Tx, caller: Caller, admin: Admin) -> DictRow:
    try:
        row = await (
            await conn.execute(
                "insert into email_template(org_id,name,subject,body_md,kind,is_active,created_by,"
                "stage_kind) values(%s,%s,%s,%s,%s,%s,%s,%s) returning *",
                (
                    caller.org_id,
                    body.name,
                    body.subject,
                    body.body_md,
                    body.kind,
                    body.is_active,
                    caller.user_id,
                    body.stage_kind,
                ),
            )
        ).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "A template with that name already exists.") from None
    assert row
    return row


@router.put("/settings/email-templates/{template_id}")
async def edit_template(
    template_id: uuid.UUID, body: Template, conn: Tx, caller: Caller, admin: Admin
) -> dict[str, str]:
    row = await (
        await conn.execute(
            "update email_template set name=%s,subject=%s,body_md=%s,kind=%s,is_active=%s,"
            "stage_kind=%s where id=%s and owner_id is null returning id",
            (
                body.name,
                body.subject,
                body.body_md,
                body.kind,
                body.is_active,
                body.stage_kind,
                template_id,
            ),
        )
    ).fetchone()
    if not row:
        raise HTTPException(404, "No such template.")
    return {"status": "saved"}


ROLE_LABELS = {
    "owner": "an owner",
    "admin": "an administrator",
    "recruiter": "a recruiter",
    "hiring_manager": "a hiring manager",
    "interviewer": "an interviewer",
    "limited": "an employee",
}


class Invitation(BaseModel):
    email: str = Field(max_length=320)
    role: Role = "interviewer"


@router.get("/team")
async def team(conn: Tx, caller: Caller, admin: Admin) -> dict[str, Any]:
    members = await (
        await conn.execute(
            "select m.user_id,u.email,u.full_name,m.role,m.is_active,"
            " m.access_role_id, r.name as access_role_name,"
            " exists(select 1 from user_totp t where t.user_id=m.user_id"
            "  and t.confirmed_at is not null) as two_factor_enabled"
            " from membership m join app_user u on u.id=m.user_id"
            " left join access_role r on r.id=m.access_role_id"
            " where not u.is_service order by u.full_name"
        )
    ).fetchall()
    invitations = await (
        await conn.execute(
            "select i.id,i.email,i.role,i.expires_at,i.accepted_at,i.revoked_at,"
            " m.status as email_status"
            " from team_invitation i left join system_email m on m.id=i.notice_email_id"
            " order by i.created_at desc"
        )
    ).fetchall()
    return {"members": members, "invitations": invitations}


@router.post("/team/invitations", status_code=201)
async def invite(body: Invitation, conn: Tx, caller: Caller, admin: Admin) -> dict[str, Any]:
    try:
        email = NewCandidate.valid_email(body.email)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    rules = await access_rules.rules_for(caller.org_id, conn)
    if not access_rules.domain_trusted(email, rules.trusted_domains):
        raise HTTPException(
            422, "Your organization only invites addresses at "
            + ", ".join(rules.trusted_domains) + ". Change that under Settings → Access.",
        )
    token = secrets.token_urlsafe(32)
    row = await (
        await conn.execute(
            "insert into team_invitation(org_id,email,role,token_hash,invited_by)"
            " values(%s,%s,%s,%s,%s) returning id,expires_at",
            (caller.org_id, email, body.role, token_hash(token), caller.user_id),
        )
    ).fetchone()
    assert row
    url = site_address() + "/accept-invitation#" + token
    # Emailed to the person invited, and also handed to the administrator to
    # pass on another way. Without the site's address the emailed link would
    # open nothing, so then it is only handed over.
    email_status = None
    if site_address():
        about = await (
            await conn.execute(
                "select o.name as org, u.full_name as inviter from organization o, app_user u"
                " where o.id=current_org_id() and u.id=%s",
                (caller.user_id,),
            )
        ).fetchone()
        assert about
        await conn.execute(
            "select team_invitation_email(%s,%s,%s)",
            (
                row["id"],
                f"{about['inviter']} invited you to join {about['org']} on openATS",
                "\n".join([
                    "Hello,",
                    "",
                    f"{about['inviter']} has invited you to join the {about['org']} hiring team"
                    f" on openATS as {ROLE_LABELS.get(body.role, body.role)}.",
                    "",
                    "Set up your account here:",
                    url,
                    "",
                    f"The link works once and expires on {row['expires_at'].day}"
                    f" {row['expires_at']:%B %Y}."
                    " If you were not expecting this, you can ignore this email.",
                ]),
            ),
        )
        email_status = "queued"
    # Queued is not sent: with no mail account the email waits in the outbox, and
    # whoever invited should know to pass the link on themselves meanwhile.
    _, email_problem = await mail_status(conn)
    return {**row, "url": url, "email_status": email_status, "email_problem": email_problem}


@router.delete("/team/invitations/{invitation_id}")
async def revoke_invitation(
    invitation_id: uuid.UUID, conn: Tx, caller: Caller, admin: Admin
) -> dict[str, str]:
    await conn.execute(
        "update team_invitation set revoked_at=now() where id=%s and accepted_at is null",
        (invitation_id,),
    )
    return {"status": "revoked"}


@router.post("/team/members/{user_id}/two-factor/reset")
async def reset_member_two_factor(
    user_id: uuid.UUID, conn: Tx, caller: Caller, admin: Admin
) -> dict[str, str]:
    """Remove a member's second factor after they lose their device, and sign them out.

    They sign in with their password and set it up again. The database decides
    who may reset whom; see migration 0050.
    """
    try:
        await two_factor.reset_member(conn, user_id)
    except psycopg.errors.NoDataFound as exc:
        raise HTTPException(404, _first_line(exc)) from None
    except psycopg.errors.InsufficientPrivilege as exc:
        raise HTTPException(403, _first_line(exc)) from None
    except psycopg.errors.RestrictViolation as exc:
        raise HTTPException(409, _first_line(exc)) from None
    return {"status": "reset"}


def _first_line(exc: Exception) -> str:
    return str(exc).splitlines()[0] + "."


class MemberChange(BaseModel):
    role: Literal["owner", "admin", "recruiter", "hiring_manager", "interviewer", "limited"]
    is_active: bool


@router.put("/team/members/{user_id}")
async def change_member(
    user_id: uuid.UUID, body: MemberChange, conn: Tx, caller: Caller, admin: Admin
) -> dict[str, str]:
    await conn.execute("select id from organization where id=%s for update", (caller.org_id,))
    current = await (
        await conn.execute(
            # An API key's service identity is managed through the key, not the team.
            "select m.role from membership m join app_user u on u.id = m.user_id"
            " where m.org_id=%s and m.user_id=%s and not u.is_service",
            (caller.org_id, user_id),
        )
    ).fetchone()
    if not current:
        raise HTTPException(404, "No such team member.")
    if (current["role"] == "owner" or body.role == "owner") and admin.role != "owner":
        raise HTTPException(403, "Only owners may change ownership.")
    try:
        await conn.execute(
            # Choosing an account role by hand replaces any custom role (0132).
            "update membership set role=%s,is_active=%s,"
            " access_role_id=case when role=%s::membership_role then access_role_id end"
            " where org_id=%s and user_id=%s",
            (body.role, body.is_active, body.role, caller.org_id, user_id),
        )
    except psycopg.errors.RestrictViolation:
        raise HTTPException(409, "Keep at least one active owner.") from None
    return {"status": "saved"}
