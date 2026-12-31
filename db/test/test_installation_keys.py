"""Keys openATS makes for itself when the server names none."""

from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

from ats.config import settings
from ats.core import sealing
from ats.core.installation_keys import keys


@pytest.fixture
def key_file(tmp_path, monkeypatch):
    path = tmp_path / "keys" / "secret.key"
    monkeypatch.setenv("SECRET_KEY_FILE", str(path))
    settings.cache_clear()
    yield path
    settings.cache_clear()


def test_each_kind_of_secret_gets_its_own_key_from_one_file(key_file):
    email, calendar, two_factor = (keys("", kind) for kind in ("email", "calendar", "two-factor"))
    assert len({email, calendar, two_factor}) == 3
    assert key_file.exists()
    # The same file gives the same keys every time, in every process.
    assert keys("", "email") == email

    sealed = sealing.seal("hunter2", email, "EMAIL_SECRET_KEYS")
    assert sealing.unseal(sealed, keys("", "email"), "EMAIL_SECRET_KEYS") == "hunter2"
    # A secret sealed for one purpose cannot be opened as another.
    with pytest.raises(sealing.CannotOpen):
        sealing.unseal(sealed, calendar, "CALENDAR_TOKEN_KEYS")


def test_keys_the_server_names_come_first(key_file):
    named = f"{Fernet.generate_key().decode()},{Fernet.generate_key().decode()}"
    assert keys(f" {named} ", "two-factor") == named
    assert not key_file.exists()


def test_an_empty_key_file_is_refused_rather_than_replaced(key_file):
    key_file.parent.mkdir(parents=True)
    key_file.write_bytes(b"")
    with pytest.raises(sealing.KeysUnusable, match="SECRET_KEY_FILE"):
        keys("", "calendar")
    assert key_file.read_bytes() == b""
