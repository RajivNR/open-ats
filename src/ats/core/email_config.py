"""Which account sends an organization's email, and the address links point to (0081).

An organization's owners and administrators set up sending in the app. Until
they do, the server's environment (EMAIL_BACKEND=smtp and SMTP_*) is used, so
an installation configured that way keeps working. The site address comes
from PUBLIC_BASE_URL when the server sets it, and otherwise from the address
saved in the app, kept here in memory so the many places that build links do
not each ask the database.
"""

from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from email.headerregistry import Address
from typing import Literal

from ats.config import settings
from ats.core import installation_keys, sealing
from ats.db import Conn

Security = Literal["starttls", "tls", "plain"]

_site_address = ""


@dataclass(frozen=True, slots=True)
class SmtpConfig:
    """Everything one SMTP submission needs."""

    host: str
    port: int
    security: Security
    username: str
    password: str
    from_address: str
    from_name: str | None
    # Where replies go: the IMAP mailbox that reads them back, when there is one.
    reply_address: str | None
    timeout: int
    # 'organization' when set up in the app, 'server' when from the environment.
    source: Literal["organization", "server"]

    def sender(self) -> str:
        """The From header: "Acme Recruiting <recruiting@acme.example>" or the bare address."""
        if not self.from_name:
            return self.from_address
        user, _, domain = self.from_address.partition("@")
        return str(Address(display_name=self.from_name, username=user, domain=domain))


# ---------------------------------------------------------------------------
# The site address
# ---------------------------------------------------------------------------


def site_address() -> str:
    """The address people reach openATS at, without a trailing slash, or "" when unknown."""
    configured = settings().public_base_url.strip().rstrip("/")
    return configured or _site_address


def site_address_fixed() -> bool:
    """Whether the server's PUBLIC_BASE_URL decides it, so the app cannot change it."""
    return bool(settings().public_base_url.strip())


def remember_site_address(value: str) -> None:
    global _site_address
    _site_address = value.strip().rstrip("/")


async def load_site_address(conn: Conn) -> str:
    """Read the address saved in the app into memory, and return it.

    Called at start-up and then every pass or half minute, so an address saved
    through another process reaches this one. PUBLIC_BASE_URL, when the server
    sets it, still comes first in site_address().
    """
    row = await (
        await conn.execute("select value from installation_setting where key = 'site_address'")
    ).fetchone()
    remember_site_address(row["value"] if row else "")
    return _site_address


# ---------------------------------------------------------------------------
# The key that seals the account password
# ---------------------------------------------------------------------------


def email_keys() -> str:
    """EMAIL_SECRET_KEYS, or a key of openATS's own (see ats.core.installation_keys)."""
    return installation_keys.keys(settings().email_secret_keys, "email")


def seal_password(password: str) -> str:
    return sealing.seal(password, email_keys(), "EMAIL_SECRET_KEYS")


def open_password(sealed: str) -> str:
    return sealing.unseal(sealed, email_keys(), "EMAIL_SECRET_KEYS")


# ---------------------------------------------------------------------------
# Which account
# ---------------------------------------------------------------------------


def server_config() -> SmtpConfig | None:
    """The account the server's environment names, if any."""
    cfg = settings()
    if cfg.email_backend != "smtp" or not cfg.smtp_host or not cfg.smtp_from_address:
        return None
    return SmtpConfig(
        host=cfg.smtp_host,
        port=cfg.smtp_port,
        security=cfg.smtp_security,
        username=cfg.smtp_username,
        password=cfg.smtp_password,
        from_address=cfg.smtp_from_address,
        from_name=None,
        reply_address=cfg.imap_reply_address or None,
        timeout=cfg.smtp_timeout_seconds,
        source="server",
    )


class AccountUnusable(Exception):
    """The organization's saved account cannot be used; the message says why."""


class UnsafeMailServer(ValueError):
    """A mail server set up in the app that the server will not connect to."""


def check_mail_server(host: str, port: int) -> None:
    """Refuse a mail server on this machine or its private network.

    Only for accounts set up in the app, whose server an administrator names;
    the server's own account is whoever runs it deciding. Checked before every
    connection, because what a name resolves to can change after it was saved.
    Blocking: call it from the thread that connects.
    """
    if settings().mail_allow_private_servers:
        return
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        raise UnsafeMailServer(
            f"No mail server called {host} could be found. Check the name."
        ) from None
    for info in infos:
        address = ipaddress.ip_address(str(info[4][0]).split("%")[0])
        if not address.is_global or address.is_multicast:
            raise UnsafeMailServer(
                f"{host} is on a private network, which mail set up here may not use. Whoever"
                " runs openATS can allow it (MAIL_ALLOW_PRIVATE_SERVERS)."
            )


async def organization_config(
    conn: Conn, org_id: object, *, even_if_off: bool = False
) -> SmtpConfig | None:
    """The account an organization set up in the app, or None when it has none switched on."""
    row = await (await conn.execute("select * from email_sending_config(%s)", (org_id,))).fetchone()
    if row is None or not (row["enabled"] or even_if_off) or not row["smtp_host"]:
        return None
    if not row["from_address"]:
        raise AccountUnusable("Set the address emails come from.")
    password = ""
    if row["smtp_password_sealed"]:
        try:
            password = open_password(row["smtp_password_sealed"])
        except (sealing.KeysUnusable, sealing.CannotOpen) as exc:
            raise AccountUnusable(
                f"The saved password cannot be read ({exc}). Enter it again under"
                " Integrations → Email."
            ) from None
    return SmtpConfig(
        host=row["smtp_host"],
        port=row["smtp_port"],
        security=row["smtp_security"],
        username=row["smtp_username"] or "",
        password=password,
        from_address=row["from_address"],
        from_name=row["from_name"],
        reply_address=settings().imap_reply_address or None,
        timeout=settings().smtp_timeout_seconds,
        source="organization",
    )


async def sending_config(conn: Conn, org_id: object) -> tuple[SmtpConfig | None, str | None]:
    """The account an organization's email goes through, and why none, when none can."""
    try:
        config = await organization_config(conn, org_id)
    except AccountUnusable as exc:
        return None, str(exc)
    config = config or server_config()
    return config, mail_problem(config is not None)


async def organization_from_address(conn: Conn) -> str | None:
    """The address the signed-in organization's email comes from, when it has an account on."""
    row = await (
        await conn.execute(
            "select from_address::text as address from email_setting"
            " where org_id = current_org_id() and enabled"
        )
    ).fetchone()
    return row["address"] if row else None


async def mail_status(conn: Conn) -> tuple[Literal["organization", "server"] | None, str | None]:
    """Which account the signed-in organization's email goes through, and why none can.

    For any member: it reads what is set up, never the password.
    """
    row = await (
        await conn.execute("select enabled from email_setting where org_id = current_org_id()")
    ).fetchone()
    source: Literal["organization", "server"] | None = (
        "organization" if row and row["enabled"] else "server" if server_config() else None
    )
    return source, mail_problem(source is not None)


def mail_problem(has_account: bool) -> str | None:
    """Why no email may leave yet, or None once it can.

    Nearly every email carries a link back into openATS: a portal sign-in, an offer
    to sign, a time to book. Without the site address those links would not
    open, so emails wait in the outbox until it is set, and time-limited links
    expire there rather than arrive broken.
    """
    if not has_account:
        return (
            "Email is not set up yet, so emails wait in the outbox. An administrator can set it"
            " up under Integrations → Email."
        )
    if not site_address():
        return (
            "The site address is not set, so links in emails would not open. Emails wait in the"
            " outbox until an administrator sets it under Integrations → Email."
        )
    return None
