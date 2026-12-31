"""The AGPL source offer the app links to."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from ats.api.main import app
from ats.config import Settings, settings


def test_source_link_works_signed_out_and_follows_the_setting(monkeypatch):
    client = TestClient(app)  # Not entered: the offer needs no database.
    answer = client.get("/api/source", follow_redirects=False)
    assert answer.status_code == 302
    assert answer.headers["location"] == settings().source_code_url

    monkeypatch.setattr(settings(), "source_code_url", "https://git.example.com/our-ats")
    answer = client.get("/api/source", follow_redirects=False)
    assert answer.headers["location"] == "https://git.example.com/our-ats"


def test_source_link_must_be_a_web_address():
    with pytest.raises(ValidationError):
        Settings(source_code_url="javascript:alert(1)")
