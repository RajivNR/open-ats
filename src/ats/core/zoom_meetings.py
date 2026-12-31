"""Zoom meetings for interviews, made through the organization's own Zoom app.

An administrator creates a Server-to-Server OAuth app in Zoom's marketplace
(scopes meeting:write:meeting:admin and meeting:delete:meeting:admin, or the
older meeting:write:admin) and saves its account ID, client ID and client
secret under Integrations → Video meetings (migration 0117). The secret is
sealed before it is stored.

The worker asks the database for Zoom work (claim_zoom_work): interviews that
want a meeting and have a time, meetings whose time or title changed, and
meetings to delete. Meetings are made on the app owner's account ("me") with
the waiting room on, so nobody joins before the interviewer admits them.
"""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime
from typing import Any

import httpx

from ats.config import settings
from ats.core import installation_keys, sealing
from ats.db import unscoped_tx

log = logging.getLogger("ats.zoom")

TOKEN_URL = "https://zoom.us/oauth/token"
API_URL = "https://api.zoom.us/v2"
TIMEOUT_SECONDS = 15

# account_id -> (token, expiry as monotonic seconds). Tokens last an hour.
_tokens: dict[tuple[str, str], tuple[str, float]] = {}


class ZoomError(Exception):
    """Zoom said no, in words an administrator can act on."""


def _keys() -> str:
    return installation_keys.keys(settings().meeting_secret_keys, "meetings")


def seal_secret(secret: str) -> str:
    return sealing.seal(secret, _keys(), "MEETING_SECRET_KEYS")


def open_secret(sealed: str) -> str:
    return sealing.unseal(sealed, _keys(), "MEETING_SECRET_KEYS")


def _explain(response: httpx.Response, doing: str) -> str:
    try:
        body = response.json()
    except ValueError:
        body = {}
    reason = body.get("reason") or body.get("message") or body.get("error") or response.text[:120]
    if response.status_code in (400, 401) and doing == "sign in":
        return (
            "Zoom did not accept the app's account ID, client ID or client secret. "
            f"Check them in the Zoom app marketplace. ({reason})"
        )
    if response.status_code == 401:
        return "Zoom refused the app's token. Check the app is still activated in Zoom."
    if response.status_code == 403 or "scope" in str(reason).lower():
        return (
            "The Zoom app is missing a permission. Give it the meeting:write and "
            f"meeting:delete scopes and activate it again. ({reason})"
        )
    if response.status_code == 429:
        return "Zoom is rate limiting this app. openATS will try again shortly."
    return f"Zoom could not {doing} ({response.status_code}): {reason}"


async def _token(client: httpx.AsyncClient, account_id: str, client_id: str, secret: str) -> str:
    cached = _tokens.get((account_id, client_id))
    if cached and cached[1] > time.monotonic() + 60:
        return cached[0]
    response = await client.post(
        TOKEN_URL,
        params={"grant_type": "account_credentials", "account_id": account_id},
        auth=(client_id, secret),
    )
    if response.status_code != 200:
        raise ZoomError(_explain(response, "sign in"))
    body = response.json()
    token = str(body["access_token"])
    _tokens[(account_id, client_id)] = (token, time.monotonic() + int(body.get("expires_in", 3600)))
    return token


def _meeting_body(row: dict[str, Any]) -> dict[str, Any]:
    start: datetime = row["scheduled_start"]
    end: datetime | None = row["scheduled_end"]
    minutes = max(15, int((end - start).total_seconds() // 60)) if end else 60
    return {
        "topic": (row["title"] or "Interview")[:200],
        "type": 2,
        # timestamptz arrives aware; Zoom takes UTC with a Z.
        "start_time": start.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "duration": minutes,
        "timezone": row["timezone"] or "UTC",
        "settings": {"waiting_room": True, "join_before_host": False},
    }


async def check_credentials(account_id: str, client_id: str, secret: str) -> None:
    """Raise ZoomError unless Zoom issues a token for these credentials."""
    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
        _tokens.pop((account_id, client_id), None)
        await _token(client, account_id, client_id, secret)


async def _upsert(
    client: httpx.AsyncClient, token: str, row: dict[str, Any]
) -> tuple[str, str | None]:
    headers = {"Authorization": f"Bearer {token}"}
    body = _meeting_body(row)
    if row["meeting_id"]:
        response = await client.patch(
            f"{API_URL}/meetings/{row['meeting_id']}", json=body, headers=headers
        )
        if response.status_code in (200, 204):
            return str(row["meeting_id"]), None
        if response.status_code != 404:
            raise ZoomError(_explain(response, "move the meeting"))
        # Deleted in Zoom by someone: make a new one rather than fail for ever.
    response = await client.post(f"{API_URL}/users/me/meetings", json=body, headers=headers)
    if response.status_code != 201:
        raise ZoomError(_explain(response, "make the meeting"))
    made = response.json()
    return str(made["id"]), str(made["join_url"])


async def _delete(client: httpx.AsyncClient, token: str, meeting_id: str) -> None:
    response = await client.delete(
        f"{API_URL}/meetings/{meeting_id}", headers={"Authorization": f"Bearer {token}"}
    )
    if response.status_code not in (200, 204, 404):
        raise ZoomError(_explain(response, "delete the meeting"))


async def sync_zoom_meetings(limit: int = 50) -> int:
    """Make, move and delete what is due. Returns how many calls succeeded."""
    async with unscoped_tx() as conn:
        rows = await (await conn.execute("select * from claim_zoom_work(%s)", (limit,))).fetchall()
    if not rows:
        return 0
    done = 0
    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
        for raw in rows:
            row = dict(raw)
            meeting_id, join_url, error = row["meeting_id"], None, None
            try:
                secret = open_secret(row["secret_sealed"])
                token = await _token(client, row["account_id"], row["client_id"], secret)
                if row["kind"] == "delete":
                    await _delete(client, token, row["meeting_id"])
                else:
                    meeting_id, join_url = await _upsert(client, token, row)
            except ZoomError as exc:
                error = str(exc)
            except httpx.TransportError as exc:
                error = f"Could not reach Zoom: {exc}"
            except Exception as exc:  # noqa: BLE001 - one bad row must not stop the rest
                error = f"{type(exc).__name__}: {exc}"
            async with unscoped_tx() as conn:
                await conn.execute(
                    "select finish_zoom_work(%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (row["kind"], row["id"], error is None, meeting_id, join_url, error,
                     row["scheduled_start"], row["scheduled_end"], row["title"]),
                )
            if error:
                log.info("Zoom %s for %s failed: %s", row["kind"], row["id"], error)
            done += int(error is None)
    return done
