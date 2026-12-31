"""Integrations → Email: the account an organization's email goes through (0081).

Owners and administrators set up the mail server, the account and the address
email comes from, then send themselves a test email to prove it works. The
password is write-only: sealed before it reaches the database and never shown
again. It is asked for again whenever the server or username changes, so a
saved password only ever goes to the server it was entered for. Without a
setup here, the server's own account sends, if it has one.

The site address, which every emailed link is built on, is set here too, and
the screen says whether background work, which sends what is queued, is running.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Annotated, Literal
from urllib.parse import urlsplit

import psycopg
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ats.api.deps import Caller, Tx, require_role
from ats.api.routers.candidates import NewCandidate
from ats.config import settings
from ats.core import background, messaging
from ats.core.auth import SessionContext
from ats.core.email_config import (
    AccountUnusable,
    load_site_address,
    mail_status,
    organization_config,
    remember_site_address,
    seal_password,
    server_config,
    site_address,
    site_address_fixed,
)
from ats.core.mail_delivery import smtp_problem
from ats.core.sealing import KeysUnusable
from ats.db import Conn, tenant_tx

Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]
router = APIRouter(prefix="/integrations", tags=["integrations"])

Security = Literal["starttls", "tls", "plain"]
HOST = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*")


class EmailAccount(BaseModel):
    enabled: bool
    smtp_host: str
    smtp_port: int
    smtp_security: Security
    smtp_username: str | None
    # The password itself is never sent back.
    password_saved: bool
    from_address: str
    from_name: str | None
    last_test_at: dt.datetime | None
    last_test_ok: bool | None
    last_test_error: str | None
    updated_at: dt.datetime


class ServerAccount(BaseModel):
    smtp_host: str
    from_address: str


class SiteAddress(BaseModel):
    address: str | None
    # 'server' when the server's PUBLIC_BASE_URL decides it, 'app' when saved here.
    source: Literal["server", "app"] | None
    # Why it cannot be changed here, when it cannot.
    locked: str | None


class BackgroundWork(BaseModel):
    # When background work last ran: sending what is queued, reminders, surveys.
    last_ran_at: dt.datetime | None
    running: bool
    # Whether this server does it inside the app, or leaves it to a separate worker.
    in_app: bool


class EmailSetup(BaseModel):
    # This organization's own account, if it has saved one.
    account: EmailAccount | None
    # The server's account, which sends while the organization has none switched on.
    server_account: ServerAccount | None
    # Whose account sends now.
    source: Literal["organization", "server"] | None
    ready: bool
    problem: str | None
    site_address: SiteAddress
    background: BackgroundWork
    # Test emails go to the signed-in administrator, at this address.
    test_recipient: str


class EmailAccountInput(BaseModel):
    enabled: bool = True
    smtp_host: str = Field(min_length=1, max_length=253)
    smtp_port: int = Field(ge=1, le=65535)
    smtp_security: Security = "starttls"
    smtp_username: str | None = Field(default=None, max_length=320)
    # Write-only. Leave out to keep the saved one; an empty string removes it.
    smtp_password: str | None = Field(default=None, max_length=1000)
    from_address: str = Field(min_length=3, max_length=320)
    from_name: str | None = Field(default=None, max_length=120)


class SiteAddressInput(BaseModel):
    address: str = Field(min_length=1, max_length=300)


class EmailTestOutcome(BaseModel):
    ok: bool
    sent_to: str
    # Why it did not go, in words someone can act on.
    problem: str | None
    setup: EmailSetup


async def _site(conn: Conn) -> SiteAddress:
    if site_address_fixed():
        return SiteAddress(
            address=site_address(),
            source="server",
            locked="Set by whoever runs this server (PUBLIC_BASE_URL), so it is changed there.",
        )
    # Fresh from the database: another process may have saved it.
    address = await load_site_address(conn) or None
    row = await (await conn.execute("select site_address_settable() as settable")).fetchone()
    return SiteAddress(
        address=address,
        source="app" if address else None,
        locked=None
        if row and row["settable"]
        else "This server hosts more than one organization, so whoever runs it sets the"
        " address (PUBLIC_BASE_URL).",
    )


async def _setup(conn: Conn) -> EmailSetup:
    row = await (
        await conn.execute(
            "select enabled, smtp_host, smtp_port, smtp_security, smtp_username,"
            " has_password as password_saved, from_address::text as from_address, from_name,"
            " last_test_at, last_test_ok, last_test_error, updated_at"
            " from email_setting where org_id = current_org_id()"
        )
    ).fetchone()
    me = await (
        await conn.execute("select email::text as email from app_user where id = current_user_id()")
    ).fetchone()
    site = await _site(conn)
    source, problem = await mail_status(conn)
    server = server_config()
    seen = await background.last_ran(conn)
    return EmailSetup(
        account=EmailAccount(**row) if row else None,
        server_account=ServerAccount(smtp_host=server.host, from_address=server.from_address)
        if server
        else None,
        source=source,
        ready=problem is None,
        problem=problem,
        site_address=site,
        background=BackgroundWork(
            last_ran_at=seen, running=background.running(seen), in_app=settings().run_worker
        ),
        test_recipient=me["email"] if me else "",
    )


@router.get("/email", response_model=EmailSetup)
async def email_setup(conn: Tx, caller: Caller, admin: Admin) -> EmailSetup:
    return await _setup(conn)


@router.put("/email", response_model=EmailSetup)
async def save_email_account(
    body: EmailAccountInput, conn: Tx, caller: Caller, admin: Admin
) -> EmailSetup:
    """Set up, change, or switch on or off the account this organization sends through."""
    host = body.smtp_host.strip().lower().rstrip(".")
    if len(host) > 253 or not HOST.fullmatch(host):
        raise HTTPException(422, "Enter the mail server's name, such as smtp.gmail.com.")
    username = (body.smtp_username or "").strip() or None
    try:
        from_address = NewCandidate.valid_email(body.from_address)
    except ValueError:
        raise HTTPException(
            422, "Enter the address emails come from, such as jobs@example.com."
        ) from None
    from_name = (body.from_name or "").strip() or None
    if from_name and re.search(r'[<>"\r\n]', from_name):
        raise HTTPException(422, "The sender name cannot contain < > or quotation marks.")

    saved = await (
        await conn.execute(
            "select smtp_host, smtp_username, has_password from email_setting"
            " where org_id = current_org_id()"
        )
    ).fetchone()
    # None keeps the saved password, "" removes it, anything else replaces it.
    password = body.smtp_password
    if (
        password is None
        and saved
        and saved["has_password"]
        and (saved["smtp_host"] != host or saved["smtp_username"] != username)
    ):
        raise HTTPException(
            422,
            "Enter the password again. A saved password is only ever sent to the server and"
            " username it was entered for.",
        )
    keeps_password = password is None and bool(saved and saved["has_password"])
    if body.smtp_security == "plain" and (password or keeps_password):
        raise HTTPException(
            422, "A password is only sent over a secure connection. Choose STARTTLS or TLS."
        )

    values: dict[str, object] = {
        "enabled": body.enabled,
        "smtp_host": host,
        "smtp_port": body.smtp_port,
        "smtp_security": body.smtp_security,
        "smtp_username": username,
        "from_address": from_address,
        "from_name": from_name,
    }
    if password is not None:
        try:
            values["smtp_password_sealed"] = seal_password(password) if password else None
        except KeysUnusable as exc:
            raise HTTPException(409, str(exc)) from None
    if saved is None:
        values.setdefault("smtp_password_sealed", None)
        columns = ", ".join(values)
        placeholders = ", ".join(f"%({name})s" for name in values)
        await conn.execute(
            f"insert into email_setting (org_id, {columns}, updated_by)"  # noqa: S608
            f" values (current_org_id(), {placeholders}, current_user_id())",
            values,
        )
    else:
        changes = ", ".join(f"{name} = %({name})s" for name in values)
        await conn.execute(
            f"update email_setting set {changes}, updated_by = current_user_id(),"  # noqa: S608
            " updated_at = now(),"
            # A test of the account as it was says nothing about it now.
            " last_test_at = case when %(retest)s then null else last_test_at end,"
            " last_test_ok = case when %(retest)s then null else last_test_ok end,"
            " last_test_error = case when %(retest)s then null else last_test_error end"
            " where org_id = current_org_id()",
            {**values, "retest": await _account_changed(conn, values)},
        )
    return await _setup(conn)


async def _account_changed(conn: Conn, values: dict[str, object]) -> bool:
    """Whether anything but switching it on or off changes how email is sent."""
    if "smtp_password_sealed" in values:
        return True
    row = await (
        await conn.execute(
            "select smtp_host, smtp_port, smtp_security, smtp_username,"
            " from_address::text as from_address, from_name"
            " from email_setting where org_id = current_org_id()"
        )
    ).fetchone()
    return row is None or any(row[name] != values[name] for name in row)


@router.delete("/email", response_model=EmailSetup)
async def remove_email_account(conn: Tx, caller: Caller, admin: Admin) -> EmailSetup:
    """Forget this organization's account and its password. The server's, if any, sends again."""
    removed = await (
        await conn.execute(
            "delete from email_setting where org_id = current_org_id() returning org_id"
        )
    ).fetchone()
    if removed is None:
        raise HTTPException(404, "This organization has no account of its own set up.")
    return await _setup(conn)


@router.post("/email/test", response_model=EmailTestOutcome)
async def send_test_email(caller: Caller, admin: Admin) -> EmailTestOutcome:
    """Send the signed-in administrator an email through the account, switched on or not.

    No transaction is held open while the mail server is talked to.
    """
    async with tenant_tx(caller) as conn:
        try:
            config = await organization_config(conn, caller.org_id, even_if_off=True)
        except AccountUnusable as exc:
            raise HTTPException(409, str(exc)) from None
        config = config or server_config()
        if config is None:
            raise HTTPException(409, "Set up the account first, then send a test email.")
        about = await (
            await conn.execute(
                "select u.email::text as email, u.full_name, o.name as organization"
                " from app_user u, organization o"
                " where u.id = current_user_id() and o.id = current_org_id()"
            )
        ).fetchone()
    assert about is not None
    ok, problem = True, None
    try:
        await messaging.get_email_sender(config).send(
            to=[about["email"]],
            subject=f"Test email from {about['organization']} on openATS",
            body_text=(
                f"Hello {about['full_name'] or 'there'},\n\n"
                f"This test email went through {config.host} from {config.sender()}, sent from"
                " Integrations → Email. If you are reading it, email from"
                f" {about['organization']} is working.\n"
            ),
            from_address=config.from_address,
        )
    except (OSError, ValueError) as exc:
        ok, problem = False, smtp_problem(exc, config)
    async with tenant_tx(caller) as conn:
        if config.source == "organization":
            await conn.execute(
                "update email_setting set last_test_at = now(), last_test_ok = %s,"
                " last_test_error = %s where org_id = current_org_id()",
                (ok, problem),
            )
        setup = await _setup(conn)
    return EmailTestOutcome(ok=ok, sent_to=about["email"], problem=problem, setup=setup)


@router.put("/site-address", response_model=EmailSetup)
async def save_site_address(
    body: SiteAddressInput, conn: Tx, caller: Caller, admin: Admin
) -> EmailSetup:
    """The address people reach openATS at, which every emailed link is built on."""
    if site_address_fixed():
        raise HTTPException(
            409, "The server's PUBLIC_BASE_URL sets the site address, so it is changed there."
        )
    address = body.address.strip().rstrip("/")
    parts = urlsplit(address)
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
    ):
        raise HTTPException(
            422, "Enter the address people reach openATS at, such as https://ats.example.com."
        )
    try:
        async with conn.transaction():
            row = await (
                await conn.execute("select set_site_address(%s) as address", (address,))
            ).fetchone()
    except psycopg.errors.InsufficientPrivilege as exc:
        raise HTTPException(403, str(exc).splitlines()[0] + ".") from None
    except psycopg.errors.CheckViolation as exc:
        raise HTTPException(422, str(exc).splitlines()[0] + ".") from None
    assert row is not None
    remember_site_address(row["address"])
    return await _setup(conn)
