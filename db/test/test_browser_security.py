"""Origin protection must block browser forgery without breaking public flows or scripts."""

from __future__ import annotations

import asyncio

import pytest
from fastapi import FastAPI
from fastapi.responses import Response
from fastapi.testclient import TestClient

from ats.api.security import BrowserSecurityMiddleware


@pytest.fixture
def browser():
    app = FastAPI()
    app.add_middleware(BrowserSecurityMiddleware)

    @app.api_route("/api/write", methods=["POST", "PUT", "PATCH", "DELETE", "GET"])
    def write():
        return {"ok": True}

    @app.post("/api/auth/sso/saml/callback")
    def callback():
        return {"needs_state_validation": True}

    @app.get("/api/public-image")
    def image():
        return Response(
            headers={
                "Cache-Control": "public, max-age=100",
                "Content-Security-Policy": "default-src 'none'; sandbox",
            }
        )

    with TestClient(
        app,
        base_url="https://ats.example",
        backend_options={"loop_factory": asyncio.SelectorEventLoop},
    ) as client:
        yield client


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
@pytest.mark.parametrize(
    "origin", ["https://evil.example", "https://untrusted.ats.example", "null"]
)
def test_unsafe_requests_reject_untrusted_origins(browser, method, origin):
    response = browser.request(method, "/api/write", headers={"Origin": origin})
    assert response.status_code == 403
    assert response.headers["cache-control"] == "private, no-store"


@pytest.mark.parametrize("origin", ["https://ats.example", "https://ATS.example:443"])
def test_same_origin_requests_work(browser, origin):
    assert browser.post("/api/write", headers={"Origin": origin}).status_code == 200


def test_fetch_metadata_and_bearer_exemption(browser):
    assert browser.post("/api/write", headers={"Sec-Fetch-Site": "same-site"}).status_code == 403
    assert browser.post("/api/write", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert browser.post("/api/write").status_code == 200
    headers = {"Origin": "https://evil.example", "Authorization": "Bearer synthetic-token"}
    assert browser.post("/api/write", headers=headers).status_code == 200
    headers["Cookie"] = "ats_session=synthetic-session"
    assert browser.post("/api/write", headers=headers).status_code == 403


def test_saml_exception_is_exact_and_gets_common_headers(browser):
    headers = {"Origin": "https://idp.example", "Sec-Fetch-Site": "cross-site"}
    assert browser.post("/api/auth/sso/saml/callback", headers=headers).status_code == 200
    assert browser.post("/api/write", headers=headers).status_code == 403
    response = browser.get("/api/write")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["x-frame-options"] == "SAMEORIGIN"
    assert "frame-ancestors 'self'" in response.headers["content-security-policy"]
    assert response.headers["strict-transport-security"] == "max-age=31536000"


def test_existing_public_cache_and_sandbox_are_preserved(browser):
    response = browser.get("/api/public-image")
    assert response.headers["cache-control"] == "public, max-age=100"
    assert "default-src 'none'; sandbox" in response.headers["content-security-policy"]
    assert "frame-ancestors 'self'" in response.headers["content-security-policy"]
