"""Encryption at rest for secrets the application must read back.

A value is sealed with the first of a comma-separated list of Fernet keys and
opened with any of them, which is how a key is rotated: put the new key first,
keep the old one until everything written under it has been rewritten or has
expired, then remove it. The database never holds the keys.
"""

from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

GENERATE_KEY = (
    'python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"'
)


class KeysUnusable(Exception):
    """The keys are missing or malformed. The message names the setting to fix."""


class CannotOpen(Exception):
    """The value was not sealed with any configured key."""


def _cipher(keys: str, setting: str) -> MultiFernet:
    parsed = [k.strip() for k in keys.split(",") if k.strip()]
    if not parsed:
        raise KeysUnusable(f"{setting} is not set.")
    try:
        return MultiFernet([Fernet(k.encode("ascii")) for k in parsed])
    except (ValueError, TypeError) as exc:
        raise KeysUnusable(f"{setting} must be Fernet keys: {GENERATE_KEY}") from exc


def seal(value: str, keys: str, setting: str) -> str:
    return _cipher(keys, setting).encrypt(value.encode("utf-8")).decode("ascii")


def unseal(value: str, keys: str, setting: str) -> str:
    try:
        return _cipher(keys, setting).decrypt(value.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise CannotOpen(f"The stored value cannot be decrypted with {setting}.") from exc
