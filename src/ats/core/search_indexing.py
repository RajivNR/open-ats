"""Telling Google's Indexing API when a careers job page changes.

Google recommends this over sitemaps for job postings: a page it has been told
about is crawled soon, so a new role is listed quickly and a closed one stops
collecting applications. See
https://developers.google.com/search/apis/indexing-api/v3/quickstart

Changes are queued by database triggers (migration 0045) in the transaction
that made them; this module sends what is due. Sending needs two settings:

- GOOGLE_INDEXING_CREDENTIALS_FILE, a service account key in JSON. The service
  account must be an owner of the careers site's property in Search Console,
  or Google answers 403 for every URL.
- the site address (PUBLIC_BASE_URL, or set under Integrations → Email), the
  address candidates reach the careers site at.

Without both, queued notifications are marked skipped rather than kept.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path

import httpx
from joserfc import jwt
from joserfc.jwk import RSAKey

from ats.config import settings
from ats.core.email_config import site_address
from ats.db import unscoped_tx

log = logging.getLogger("ats.search_indexing")

SCOPE = "https://www.googleapis.com/auth/indexing"
PUBLISH_URL = "https://indexing.googleapis.com/v3/urlNotifications:publish"
DEFAULT_TOKEN_URI = "https://oauth2.googleapis.com/token"
TIMEOUT_SECONDS = 15


class IndexingError(RuntimeError):
    pass


@dataclass(frozen=True)
class ServiceAccount:
    client_email: str
    private_key: str
    private_key_id: str | None
    token_uri: str

    @classmethod
    def load(cls, path: str) -> ServiceAccount:
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            return cls(
                client_email=data["client_email"],
                private_key=data["private_key"],
                private_key_id=data.get("private_key_id"),
                token_uri=data.get("token_uri") or DEFAULT_TOKEN_URI,
            )
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise IndexingError(
                f"GOOGLE_INDEXING_CREDENTIALS_FILE is not a readable service account key: {exc}"
            ) from exc


def assertion(account: ServiceAccount, now: int | None = None) -> str:
    """The signed JWT a service account exchanges for an access token."""
    issued = int(time.time()) if now is None else now
    header = {"alg": "RS256", "typ": "JWT"}
    if account.private_key_id:
        header["kid"] = account.private_key_id
    claims = {
        "iss": account.client_email,
        "scope": SCOPE,
        "aud": account.token_uri,
        "iat": issued,
        "exp": issued + 3600,
    }
    return jwt.encode(header, claims, RSAKey.import_key(account.private_key))


# One token per worker process, reused until shortly before it expires.
_token: tuple[str, str, float] | None = None  # (client_email, token, expires at)


async def access_token(client: httpx.AsyncClient, account: ServiceAccount) -> str:
    global _token
    if _token and _token[0] == account.client_email and _token[2] > time.time() + 60:
        return _token[1]
    try:
        response = await client.post(
            account.token_uri,
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": assertion(account),
            },
        )
    except httpx.HTTPError as exc:
        raise IndexingError(f"Could not reach Google for a token: {exc}") from exc
    if response.status_code != 200:
        raise IndexingError(
            f"Google refused the service account ({response.status_code}): {response.text[:200]}"
        )
    body = response.json()
    _token = (account.client_email, body["access_token"], time.time() + int(body["expires_in"]))
    return _token[1]


def forget_token() -> None:
    global _token
    _token = None


async def _publish(
    client: httpx.AsyncClient, token: str, url: str, kind: str
) -> tuple[bool, int | None, str | None]:
    try:
        response = await client.post(
            PUBLISH_URL,
            json={"url": url, "type": kind},
            headers={"Authorization": f"Bearer {token}"},
        )
    except httpx.HTTPError as exc:
        return False, None, f"{type(exc).__name__}: {exc}"[:500]
    if response.status_code == 200:
        return True, 200, None
    detail = response.text[:300]
    if response.status_code == 403:
        detail = (
            "Google refused this URL. Add the service account as an owner of the "
            f"site in Search Console. {detail}"
        )
    return False, response.status_code, detail


async def notify_google(limit: int = 50, transport: httpx.AsyncBaseTransport | None = None) -> int:
    """Send due notifications. Returns how many Google accepted."""
    cfg = settings()
    if not cfg.google_indexing_credentials_file or not site_address():
        async with unscoped_tx() as conn:
            await conn.execute("select skip_search_notifications()")
        return 0

    # Read before claiming, so a broken key leaves the queue as it was.
    account = ServiceAccount.load(cfg.google_indexing_credentials_file)
    async with unscoped_tx() as conn:
        rows = await (
            await conn.execute("select * from claim_search_notifications(%s)", (limit,))
        ).fetchall()
    if not rows:
        return 0

    base = site_address()
    sent = 0
    async with httpx.AsyncClient(
        timeout=TIMEOUT_SECONDS, follow_redirects=False, transport=transport
    ) as client:
        try:
            token: str | None = await access_token(client, account)
            failure = None
        except IndexingError as exc:
            token, failure = None, str(exc)
        for row in rows:
            if token is None:
                ok, status_code, error = False, None, failure
            else:
                ok, status_code, error = await _publish(
                    client, token, base + row["url_path"], row["kind"]
                )
                if status_code == 401:
                    forget_token()
            async with unscoped_tx() as conn:
                await conn.execute(
                    "select finish_search_notification(%s, %s, %s, %s)",
                    (row["id"], ok, status_code, error),
                )
            if not ok:
                log.info("Google indexing notification %s failed: %s", row["id"], error)
            sent += int(ok)
    return sent
