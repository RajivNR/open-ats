"""Keys for the secrets openATS keeps, when the server names none.

Four kinds of secret are encrypted before they are stored: mail account
passwords, calendar tokens and client secrets, the authenticator secrets
behind two-factor sign-in, and speech-to-text API keys. Each is sealed with
the keys its own setting names when the server sets them (EMAIL_SECRET_KEYS,
CALENDAR_TOKEN_KEYS, TWO_FACTOR_SECRET_KEYS, TRANSCRIPTION_SECRET_KEYS:
Fernet keys, comma separated, the first encrypting and any decrypting, so a
key can be rotated).

Without them, openATS makes one random key the first time a secret is sealed and
keeps it in SECRET_KEY_FILE, readable only by the account openATS runs as. Each
kind of secret gets its own key derived from that one, so a secret sealed for
one purpose cannot be opened as another. That is what lets an administrator
switch on calendars or two-factor sign-in without anyone editing the server's
configuration. Back the file up with the database: a secret sealed under a
lost key has to be entered again, and members using two-factor sign-in would
need an administrator to reset it.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import stat
from functools import lru_cache
from pathlib import Path
from typing import Literal

from cryptography.fernet import Fernet

from ats.config import settings
from ats.core import sealing

Purpose = Literal[
    "email", "calendar", "two-factor", "transcription", "chat", "imports", "meetings", "texting",
    "esign",
]


@lru_cache
def _installation_key(path: str) -> bytes:
    """The key in the file, made first if there is none.

    Made under a temporary name and linked into place, so two processes
    starting together cannot each keep a different key: the second link fails
    and that process reads the first one's.
    """
    target = Path(path)
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        scratch = target.with_name(f"{target.name}.{os.getpid()}.tmp")
        scratch.write_bytes(Fernet.generate_key())
        try:
            os.chmod(scratch, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass  # Windows keeps its own permissions.
        try:
            os.link(scratch, target)
        except FileExistsError:
            pass
        except OSError:
            # A file system without hard links: move it into place instead.
            if not target.exists():
                os.replace(scratch, target)
        finally:
            scratch.unlink(missing_ok=True)
    key = target.read_bytes().strip()
    if not key:
        raise sealing.KeysUnusable(
            f"SECRET_KEY_FILE ({path}) is empty. Restore it from a backup, or delete it to"
            " make a new key."
        )
    return key


def keys(configured: str, purpose: Purpose) -> str:
    """The keys to seal and open this kind of secret with."""
    if configured.strip():
        return configured.strip()
    derived = hmac.new(
        _installation_key(settings().secret_key_file), f"ats/{purpose}".encode(), hashlib.sha256
    ).digest()
    return base64.urlsafe_b64encode(derived).decode("ascii")
