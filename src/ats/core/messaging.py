"""Sending a message to a candidate.

Mirrors storage.py's shape: a Protocol, and a development backend that needs
no account so a contributor has a working compose-and-send flow within a
minute of cloning. Which account an organization's email goes through, and
whether it can go at all, is decided in ats.core.email_config.
"""

from __future__ import annotations

import logging
from typing import Protocol

from ats.core.email_config import SmtpConfig
from ats.core.mail_delivery import Attachment, SmtpEmailSender

logger = logging.getLogger("ats.messaging")


class EmailSender(Protocol):
    async def send(
        self,
        *,
        to: list[str],
        subject: str,
        body_text: str,
        from_address: str,
        message_id: str | None = None,
        calendar: tuple[str, str] | None = None,
        attachment: Attachment | None = None,
    ) -> str | None:
        """Send one message. Returns a provider message id, or None if the
        backend does not track one. `calendar` is an iTIP method and body,
        attached so calendar applications offer to add the event. `attachment`
        is one file, such as a signed offer letter.
        """
        ...


class LoggingEmailSender:
    """Development and self-host default. Logs rather than delivering."""

    async def send(
        self,
        *,
        to: list[str],
        subject: str,
        body_text: str,
        from_address: str,
        message_id: str | None = None,
        calendar: tuple[str, str] | None = None,
        attachment: Attachment | None = None,
    ) -> str | None:
        # No addresses or subject: this line reaches the server's log.
        logger.info("email not delivered (no provider configured): %s recipient(s)", len(to))
        return None


def get_email_sender(config: SmtpConfig | None) -> EmailSender:
    """A sender through this account, or one that only logs when there is none."""
    return SmtpEmailSender(config) if config is not None else LoggingEmailSender()
