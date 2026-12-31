"""Administrator-typed integration URLs cannot reach the server's own network."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from ats.config import settings
from ats.core import outbound


@pytest.fixture(autouse=True)
def fresh_settings(monkeypatch):
    monkeypatch.delenv("INTEGRATIONS_ALLOW_PRIVATE_ADDRESSES", raising=False)
    settings.cache_clear()
    yield
    settings.cache_clear()


def _get(url: str, handler) -> httpx.Response:
    async def go():
        async with outbound.client(transport=httpx.MockTransport(handler)) as client:
            return await client.get(url, follow_redirects=True)

    return asyncio.run(go())


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:5432/",
    "http://169.254.169.254/latest/meta-data/",
    "http://10.0.0.5/",
    "http://localhost:8000/api/jobs",
])
def test_internal_addresses_are_refused(url):
    with pytest.raises(httpx.ConnectError, match="private or internal"):
        _get(url, lambda request: httpx.Response(200))


def test_a_redirect_into_the_network_is_refused():
    def handler(request):
        if request.url.host == "1.1.1.1":
            return httpx.Response(302, headers={"location": "http://169.254.169.254/"})
        return httpx.Response(200, text="secret")

    with pytest.raises(httpx.ConnectError, match="private or internal"):
        _get("http://1.1.1.1/download", handler)


def test_public_addresses_and_the_operator_switch_pass(monkeypatch):
    assert _get("http://1.1.1.1/", lambda r: httpx.Response(200)).status_code == 200
    monkeypatch.setenv("INTEGRATIONS_ALLOW_PRIVATE_ADDRESSES", "true")
    settings.cache_clear()
    assert _get("http://127.0.0.1/", lambda r: httpx.Response(200)).status_code == 200
