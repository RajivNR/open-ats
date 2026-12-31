"""Browser request-origin checks and common response protections.

Bearer clients without browser cookies remain usable. SAML's single cross-site
POST callback has its own signed response and browser-state validation.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
SAML_CALLBACK = "/api/auth/sso/saml/callback"


def _origin(value: str) -> tuple[str, str, int] | None:
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
        ):
            return None
        return (
            parsed.scheme,
            parsed.hostname.lower(),
            parsed.port or (443 if parsed.scheme == "https" else 80),
        )
    except ValueError:
        return None


def _refuse_origin(scope: Scope, headers: Headers) -> bool:
    if scope["method"] in SAFE_METHODS or not scope["path"].startswith("/api/"):
        return False
    if scope["method"] == "POST" and scope["path"] == SAML_CALLBACK:
        return False
    if headers.get("authorization", "").lower().startswith("bearer ") and not headers.get("cookie"):
        return False
    source = headers.get("origin")
    fetch_site = headers.get("sec-fetch-site", "").lower()
    if fetch_site == "cross-site":
        return True
    if source is not None:
        host = headers.get("host", "")
        expected = _origin(f"{scope['scheme']}://{host}")
        return expected is None or _origin(source) != expected
    # Modern browsers identify sibling origins as same-site. Without an Origin
    # those unsafe requests cannot be validated. Scripts without browser
    # metadata still work; SameSite=Lax alone does not protect sibling origins.
    return fetch_site == "same-site"


class BrowserSecurityMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def protected_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault("X-Content-Type-Options", "nosniff")
                headers.setdefault("Referrer-Policy", "no-referrer")
                headers.setdefault("X-Frame-Options", "SAMEORIGIN")
                # Baseline framing/base/object restrictions. Script/style policy
                # needs separate testing of Swagger and branded careers pages.
                policy = headers.get("Content-Security-Policy", "")
                if "frame-ancestors" not in policy.lower():
                    policy = (
                        policy.rstrip("; ") + "; frame-ancestors 'self'"
                        if policy
                        else ("frame-ancestors 'self'; base-uri 'self'; object-src 'none'")
                    )
                    headers["Content-Security-Policy"] = policy
                if scope["path"].startswith("/api/") or scope["path"] in {"/health", "/ready"}:
                    headers.setdefault("Cache-Control", "private, no-store")
                if scope["scheme"] == "https":
                    headers.setdefault("Strict-Transport-Security", "max-age=31536000")
            await send(message)

        if _refuse_origin(scope, Headers(scope=scope)):
            response = JSONResponse(
                {"detail": "This request must come from the same origin as openATS."},
                status_code=403,
            )
            await response(scope, receive, protected_send)
            return
        await self.app(scope, receive, protected_send)
