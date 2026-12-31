"""API keys, webhooks, chat channels and video meetings, administered by owners and admins.

Secrets are shown once. An API key's token and a webhook's signing secret come
back in the response that creates (or rotates) them and never again: lists show
a recognizable prefix only. API keys themselves cannot reach anything here.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any, Literal

import httpx
import psycopg
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from ats.api.deps import Caller, Tx, require_role
from ats.api.routers.scim import new_token as new_scim_token
from ats.core import zoom_meetings
from ats.core.auth import SessionContext, new_api_key, token_hash
from ats.core.chat_notices import (
    CHAT_EVENTS,
    BadChannelUrl,
    check_channel_url,
    seal_url,
    url_hint,
)
from ats.core.email_config import site_address
from ats.core.webhooks import EVENT_TYPES, UnsafeWebhookUrl, check_destination, new_secret

router = APIRouter(prefix="/integrations", tags=["integrations"])
Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]


def _forbidden_for_keys(admin: SessionContext) -> None:
    # Defence in depth: the key allowlist already refuses this prefix.
    if admin.api_key_id is not None:
        raise HTTPException(403, "API keys cannot manage integrations.")


# ---------------------------------------------------------------------------
# API keys
# ---------------------------------------------------------------------------


class NewApiKey(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    access: Literal["read_only", "read_write"] = "read_only"
    expires_in_days: int | None = Field(default=None, ge=1, le=730)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value


class ApiKeyRow(BaseModel):
    id: uuid.UUID
    name: str
    prefix: str
    access: Literal["read_only", "read_write"]
    created_at: dt.datetime
    created_by_name: str | None
    expires_at: dt.datetime | None
    last_used_at: dt.datetime | None
    revoked_at: dt.datetime | None
    status: Literal["active", "expired", "revoked"]


class IssuedApiKey(ApiKeyRow):
    token: str


_KEY_SELECT = """
    select k.id, k.name, k.prefix, k.access::text as access, k.created_at,
           u.full_name as created_by_name, k.expires_at, k.last_used_at, k.revoked_at,
           case when k.revoked_at is not null then 'revoked'
                when k.expires_at is not null and k.expires_at <= now() then 'expired'
                else 'active' end as status
      from api_key k left join app_user u on u.id = k.created_by
"""


async def _key(conn: Tx, key_id: uuid.UUID) -> ApiKeyRow:
    row = await (await conn.execute(_KEY_SELECT + " where k.id = %s", (key_id,))).fetchone()
    if row is None:
        raise HTTPException(404, "No such API key.")
    return ApiKeyRow(**row)


@router.get("/api-keys", response_model=list[ApiKeyRow])
async def list_keys(conn: Tx, caller: Caller, admin: Admin) -> list[ApiKeyRow]:
    _forbidden_for_keys(admin)
    rows = await (
        await conn.execute(_KEY_SELECT + " order by k.revoked_at nulls first, k.created_at desc")
    ).fetchall()
    return [ApiKeyRow(**row) for row in rows]


@router.post("/api-keys", response_model=IssuedApiKey, status_code=201)
async def issue_key(body: NewApiKey, conn: Tx, caller: Caller, admin: Admin) -> IssuedApiKey:
    """The token is in this response only. Store it where the integration keeps secrets."""
    _forbidden_for_keys(admin)
    token, prefix = new_api_key()
    expires = (
        dt.datetime.now(dt.UTC) + dt.timedelta(days=body.expires_in_days)
        if body.expires_in_days
        else None
    )
    try:
        async with conn.transaction():
            row = await (
                await conn.execute(
                    "select issue_api_key(%s, %s, %s, %s, %s) as id",
                    (body.name, body.access, token_hash(token), prefix, expires),
                )
            ).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "An API key with that name already exists.") from None
    assert row is not None
    issued = await _key(conn, row["id"])
    return IssuedApiKey(**issued.model_dump(), token=token)


@router.post("/api-keys/{key_id}/revoke", response_model=ApiKeyRow)
async def revoke_key(key_id: uuid.UUID, conn: Tx, caller: Caller, admin: Admin) -> ApiKeyRow:
    """Takes effect on the key's next request."""
    _forbidden_for_keys(admin)
    await _key(conn, key_id)
    await conn.execute("select revoke_api_key(%s)", (key_id,))
    return await _key(conn, key_id)


# ---------------------------------------------------------------------------
# Webhooks
# ---------------------------------------------------------------------------

EventType = Literal[
    "application.created",
    "application.stage_changed",
    "application.on_hold",
    "application.resumed",
    "application.rejected",
    "application.withdrawn",
    "application.reopened",
    "application.hired",
    "offer.extended",
    "offer.accepted",
    "offer.declined",
    "onboarding.started",
    "candidate.erased",
]
assert set(EventType.__args__) == set(EVENT_TYPES)  # type: ignore[attr-defined]


class WebhookFields(BaseModel):
    url: str = Field(min_length=8, max_length=2000)
    description: str | None = Field(default=None, max_length=500)
    events: list[EventType] = Field(min_length=1, max_length=50)
    is_active: bool = True


class WebhookRow(BaseModel):
    id: uuid.UUID
    url: str
    description: str | None
    events: list[str]
    is_active: bool
    secret_prefix: str
    created_at: dt.datetime
    pending: int
    delivered: int
    failed: int
    last_delivery_at: dt.datetime | None


class WebhookWithSecret(WebhookRow):
    secret: str


class DeliveryRow(BaseModel):
    id: uuid.UUID
    event_id: uuid.UUID
    event_type: str
    status: Literal["pending", "sending", "delivered", "failed"]
    attempts: int
    last_status_code: int | None
    last_error: str | None
    next_attempt_at: dt.datetime
    delivered_at: dt.datetime | None
    created_at: dt.datetime


class EventInfo(BaseModel):
    type: str
    description: str


EVENT_DESCRIPTIONS = {
    "application.created": "An application was made, on the careers site or by a recruiter.",
    "application.stage_changed": "An application moved to another stage.",
    "application.on_hold": "An application was put on hold.",
    "application.resumed": "An application on hold was resumed.",
    "application.rejected": "An application was rejected, with its reason code.",
    "application.withdrawn": "An application was withdrawn.",
    "application.reopened": "A closed application was reopened.",
    "application.hired": "A candidate was hired.",
    "offer.extended": "An offer was extended.",
    "offer.accepted": "An offer was accepted.",
    "offer.declined": "An offer was declined.",
    "onboarding.started": "An accepted offer started getting the new hire ready to start.",
    "candidate.erased": "A candidate's personal data was erased. Erase your copies too.",
}

_WEBHOOK_SELECT = """
    select e.id, e.url, e.description, e.events, e.is_active, e.created_at,
           left(e.secret, 10) as secret_prefix,
           count(d.id) filter (where d.status in ('pending', 'sending')) as pending,
           count(d.id) filter (where d.status = 'delivered') as delivered,
           count(d.id) filter (where d.status = 'failed') as failed,
           max(d.last_attempt_at) as last_delivery_at
      from webhook_endpoint e
      left join webhook_delivery d on d.endpoint_id = e.id
"""
_WEBHOOK_GROUP = " group by e.id"


async def _webhook(conn: Tx, webhook_id: uuid.UUID) -> WebhookRow:
    row = await (
        await conn.execute(_WEBHOOK_SELECT + " where e.id = %s" + _WEBHOOK_GROUP, (webhook_id,))
    ).fetchone()
    if row is None:
        raise HTTPException(404, "No such webhook.")
    return WebhookRow(**row)


async def _safe_url(url: str) -> str:
    url = url.strip()
    try:
        await check_destination(url)
    except UnsafeWebhookUrl as exc:
        raise HTTPException(422, str(exc)) from None
    return url


@router.get("/events", response_model=list[EventInfo])
async def events(caller: Caller, admin: Admin) -> list[EventInfo]:
    """Every event a webhook can subscribe to."""
    return [EventInfo(type=t, description=EVENT_DESCRIPTIONS[t]) for t in EVENT_TYPES]


@router.get("/webhooks", response_model=list[WebhookRow])
async def list_webhooks(conn: Tx, caller: Caller, admin: Admin) -> list[WebhookRow]:
    _forbidden_for_keys(admin)
    rows = await (
        await conn.execute(_WEBHOOK_SELECT + _WEBHOOK_GROUP + " order by e.created_at")
    ).fetchall()
    return [WebhookRow(**row) for row in rows]


@router.post("/webhooks", response_model=WebhookWithSecret, status_code=201)
async def create_webhook(
    body: WebhookFields, conn: Tx, caller: Caller, admin: Admin
) -> WebhookWithSecret:
    """The signing secret is in this response only."""
    _forbidden_for_keys(admin)
    url = await _safe_url(body.url)
    secret = new_secret()
    row = await (
        await conn.execute(
            "insert into webhook_endpoint (org_id, url, description, events, secret, is_active,"
            " created_by) values (%s,%s,%s,%s,%s,%s,%s) returning id",
            (
                caller.org_id,
                url,
                body.description,
                sorted(set(body.events)),
                secret,
                body.is_active,
                caller.user_id,
            ),
        )
    ).fetchone()
    assert row is not None
    created = await _webhook(conn, row["id"])
    return WebhookWithSecret(**created.model_dump(), secret=secret)


@router.put("/webhooks/{webhook_id}", response_model=WebhookRow)
async def edit_webhook(
    webhook_id: uuid.UUID, body: WebhookFields, conn: Tx, caller: Caller, admin: Admin
) -> WebhookRow:
    _forbidden_for_keys(admin)
    await _webhook(conn, webhook_id)
    url = await _safe_url(body.url)
    await conn.execute(
        "update webhook_endpoint set url=%s, description=%s, events=%s, is_active=%s where id=%s",
        (url, body.description, sorted(set(body.events)), body.is_active, webhook_id),
    )
    return await _webhook(conn, webhook_id)


@router.post("/webhooks/{webhook_id}/rotate-secret", response_model=WebhookWithSecret)
async def rotate_secret(
    webhook_id: uuid.UUID, conn: Tx, caller: Caller, admin: Admin
) -> WebhookWithSecret:
    """Deliveries from now on are signed with the new secret, including retries."""
    _forbidden_for_keys(admin)
    await _webhook(conn, webhook_id)
    secret = new_secret()
    await conn.execute("update webhook_endpoint set secret=%s where id=%s", (secret, webhook_id))
    current = await _webhook(conn, webhook_id)
    return WebhookWithSecret(**current.model_dump(), secret=secret)


@router.post("/webhooks/{webhook_id}/test", response_model=WebhookRow)
async def test_webhook(webhook_id: uuid.UUID, conn: Tx, caller: Caller, admin: Admin) -> WebhookRow:
    """Queue a `ping` event to this endpoint only. The worker sends it."""
    _forbidden_for_keys(admin)
    await _webhook(conn, webhook_id)
    await conn.execute("select webhook_ping(%s)", (webhook_id,))
    return await _webhook(conn, webhook_id)


@router.get("/webhooks/{webhook_id}/deliveries", response_model=list[DeliveryRow])
async def deliveries(
    webhook_id: uuid.UUID, conn: Tx, caller: Caller, admin: Admin
) -> list[DeliveryRow]:
    _forbidden_for_keys(admin)
    await _webhook(conn, webhook_id)
    rows = await (
        await conn.execute(
            "select id, event_id, event_type, status::text as status, attempts, last_status_code,"
            " last_error, next_attempt_at, delivered_at, created_at from webhook_delivery"
            " where endpoint_id = %s order by created_at desc, id desc limit 100",
            (webhook_id,),
        )
    ).fetchall()
    return [DeliveryRow(**row) for row in rows]


@router.post("/deliveries/{delivery_id}/retry", response_model=DeliveryRow)
async def retry_delivery(
    delivery_id: uuid.UUID, conn: Tx, caller: Caller, admin: Admin
) -> DeliveryRow:
    """Send a failed delivery again, from its first attempt."""
    _forbidden_for_keys(admin)
    retried = await (
        await conn.execute("select retry_webhook_delivery(%s) as ok", (delivery_id,))
    ).fetchone()
    if not retried or not retried["ok"]:
        raise HTTPException(409, "Only a failed delivery can be retried.")
    row = await (
        await conn.execute(
            "select id, event_id, event_type, status::text as status, attempts, last_status_code,"
            " last_error, next_attempt_at, delivered_at, created_at from webhook_delivery"
            " where id = %s",
            (delivery_id,),
        )
    ).fetchone()
    assert row is not None
    return DeliveryRow(**row)


# ---------------------------------------------------------------------------
# Slack and Microsoft Teams channels
# ---------------------------------------------------------------------------

ChatEvent = Literal[
    "application.created",
    "application.stage_changed",
    "application.on_hold",
    "application.rejected",
    "application.withdrawn",
    "application.hired",
    "offer.extended",
    "offer.accepted",
    "offer.declined",
    "onboarding.started",
]
assert set(ChatEvent.__args__) == set(CHAT_EVENTS)  # type: ignore[attr-defined]


class ChatChannelFields(BaseModel):
    kind: Literal["slack", "teams", "discord", "telegram"]
    name: str = Field(min_length=1, max_length=100)
    # Required when adding a channel; left out when editing, it stays as it was.
    url: str | None = Field(default=None, min_length=12, max_length=2000)
    events: list[ChatEvent] = Field(min_length=1, max_length=20)
    include_names: bool = False
    is_active: bool = True

    @field_validator("name")
    @classmethod
    def _trimmed(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Name the channel.")
        return value


class ChatChannelRow(BaseModel):
    id: uuid.UUID
    kind: Literal["slack", "teams", "discord", "telegram"]
    name: str
    url_hint: str
    events: list[str]
    include_names: bool
    is_active: bool
    created_at: dt.datetime
    pending: int
    delivered: int
    failed: int
    last_delivery_at: dt.datetime | None
    last_error: str | None


_CHAT_SELECT = """
    select c.id, c.kind, c.name, c.url_hint, c.events, c.include_names, c.is_active,
           c.created_at,
           count(d.id) filter (where d.status in ('pending', 'sending')) as pending,
           count(d.id) filter (where d.status = 'delivered') as delivered,
           count(d.id) filter (where d.status = 'failed') as failed,
           max(d.last_attempt_at) as last_delivery_at,
           (select x.last_error from chat_delivery x
             where x.channel_id = c.id and x.last_error is not null
             order by x.last_attempt_at desc limit 1) as last_error
      from chat_channel c
      left join chat_delivery d on d.channel_id = c.id
"""


async def _chat_channel(conn: Tx, channel_id: uuid.UUID) -> ChatChannelRow:
    row = await (
        await conn.execute(_CHAT_SELECT + " where c.id = %s group by c.id", (channel_id,))
    ).fetchone()
    if row is None:
        raise HTTPException(404, "No such channel.")
    return ChatChannelRow(**row)


async def _sealed_channel_url(kind: str, url: str) -> tuple[str, str]:
    try:
        checked = await check_channel_url(kind, url)
    except BadChannelUrl as exc:
        raise HTTPException(422, str(exc)) from None
    return seal_url(checked), url_hint(checked)


@router.get("/chat-events", response_model=list[EventInfo])
async def chat_events(caller: Caller, admin: Admin) -> list[EventInfo]:
    """The events a chat channel can hear."""
    return [EventInfo(type=t, description=EVENT_DESCRIPTIONS[t]) for t in CHAT_EVENTS]


@router.get("/chat-channels", response_model=list[ChatChannelRow])
async def list_chat_channels(conn: Tx, caller: Caller, admin: Admin) -> list[ChatChannelRow]:
    _forbidden_for_keys(admin)
    rows = await (
        await conn.execute(_CHAT_SELECT + " group by c.id order by c.created_at")
    ).fetchall()
    return [ChatChannelRow(**row) for row in rows]


@router.post("/chat-channels", response_model=ChatChannelRow, status_code=201)
async def add_chat_channel(
    body: ChatChannelFields, conn: Tx, caller: Caller, admin: Admin
) -> ChatChannelRow:
    """The channel's address is sealed before it is stored and never shown again."""
    _forbidden_for_keys(admin)
    if not body.url:
        raise HTTPException(422, "Paste the channel's webhook address.")
    sealed, hint = await _sealed_channel_url(body.kind, body.url)
    row = await (
        await conn.execute(
            "insert into chat_channel (org_id, kind, name, url_sealed, url_hint, events,"
            " include_names, is_active, created_by) values (%s,%s,%s,%s,%s,%s,%s,%s,%s)"
            " returning id",
            (
                caller.org_id,
                body.kind,
                body.name,
                sealed,
                hint,
                sorted(set(body.events)),
                body.include_names,
                body.is_active,
                caller.user_id,
            ),
        )
    ).fetchone()
    assert row is not None
    return await _chat_channel(conn, row["id"])


@router.put("/chat-channels/{channel_id}", response_model=ChatChannelRow)
async def edit_chat_channel(
    channel_id: uuid.UUID, body: ChatChannelFields, conn: Tx, caller: Caller, admin: Admin
) -> ChatChannelRow:
    _forbidden_for_keys(admin)
    current = await _chat_channel(conn, channel_id)
    if body.kind != current.kind and not body.url:
        raise HTTPException(422, "Paste the new channel's webhook address.")
    if body.url:
        sealed, hint = await _sealed_channel_url(body.kind, body.url)
        await conn.execute(
            "update chat_channel set url_sealed=%s, url_hint=%s where id=%s",
            (sealed, hint, channel_id),
        )
    await conn.execute(
        "update chat_channel set kind=%s, name=%s, events=%s, include_names=%s, is_active=%s"
        " where id=%s",
        (
            body.kind,
            body.name,
            sorted(set(body.events)),
            body.include_names,
            body.is_active,
            channel_id,
        ),
    )
    return await _chat_channel(conn, channel_id)


@router.delete("/chat-channels/{channel_id}", status_code=204)
async def remove_chat_channel(
    channel_id: uuid.UUID, conn: Tx, caller: Caller, admin: Admin
) -> None:
    _forbidden_for_keys(admin)
    await _chat_channel(conn, channel_id)
    await conn.execute("delete from chat_channel where id = %s", (channel_id,))


@router.post("/chat-channels/{channel_id}/test", response_model=ChatChannelRow)
async def test_chat_channel(
    channel_id: uuid.UUID, conn: Tx, caller: Caller, admin: Admin
) -> ChatChannelRow:
    """Queue a message saying the channel is connected. The worker sends it."""
    _forbidden_for_keys(admin)
    await _chat_channel(conn, channel_id)
    await conn.execute("select chat_test(%s)", (channel_id,))
    return await _chat_channel(conn, channel_id)


# ---------------------------------------------------------------------------
# SCIM provisioning (0109)
# ---------------------------------------------------------------------------

ProvisionedRole = Literal["admin", "recruiter", "hiring_manager", "interviewer"]


class ScimTokenInfo(BaseModel):
    prefix: str
    created_at: dt.datetime
    last_used_at: dt.datetime | None


class ScimSetup(BaseModel):
    # What the identity provider is given as the SCIM base URL.
    base_url: str | None
    default_role: ProvisionedRole
    token: ScimTokenInfo | None
    # People added by SCIM sign in through single sign-on.
    sso_active: bool


class ScimSettings(BaseModel):
    default_role: ProvisionedRole = "interviewer"


class IssuedScimToken(ScimSetup):
    secret: str


async def _scim_setup(conn: Tx) -> ScimSetup:
    token = await (
        await conn.execute(
            "select prefix, created_at, last_used_at, default_role::text as default_role"
            " from scim_token where revoked_at is null"
        )
    ).fetchone()
    sso = await (
        await conn.execute("select exists(select 1 from identity_provider where is_active) as on")
    ).fetchone()
    base = site_address()
    return ScimSetup(
        base_url=f"{base}/api/scim/v2" if base else None,
        default_role=token["default_role"] if token else "interviewer",
        token=ScimTokenInfo(**{k: token[k] for k in ("prefix", "created_at", "last_used_at")})
        if token
        else None,
        sso_active=bool(sso and sso["on"]),
    )


@router.get("/scim", response_model=ScimSetup)
async def scim_setup(conn: Tx, caller: Caller, admin: Admin) -> ScimSetup:
    _forbidden_for_keys(admin)
    return await _scim_setup(conn)


@router.post("/scim/token", response_model=IssuedScimToken, status_code=201)
async def issue_scim_token(
    body: ScimSettings, conn: Tx, caller: Caller, admin: Admin
) -> IssuedScimToken:
    """A new token, shown in this response only. The previous one stops working."""
    _forbidden_for_keys(admin)
    secret, prefix = new_scim_token()
    await conn.execute("update scim_token set revoked_at = now() where revoked_at is null")
    await conn.execute(
        "insert into scim_token (org_id, token_hash, prefix, default_role, created_by)"
        " values (%s,%s,%s,%s,%s)",
        (caller.org_id, token_hash(secret), prefix, body.default_role, caller.user_id),
    )
    setup = await _scim_setup(conn)
    return IssuedScimToken(**setup.model_dump(), secret=secret)


@router.put("/scim", response_model=ScimSetup)
async def save_scim(body: ScimSettings, conn: Tx, caller: Caller, admin: Admin) -> ScimSetup:
    _forbidden_for_keys(admin)
    await conn.execute(
        "update scim_token set default_role = %s where revoked_at is null", (body.default_role,)
    )
    return await _scim_setup(conn)


@router.delete("/scim/token", response_model=ScimSetup)
async def revoke_scim_token(conn: Tx, caller: Caller, admin: Admin) -> ScimSetup:
    """Stop provisioning. People already added stay as they are."""
    _forbidden_for_keys(admin)
    await conn.execute("update scim_token set revoked_at = now() where revoked_at is null")
    return await _scim_setup(conn)


# ---------------------------------------------------------------------------
# Video meetings: Zoom and Jitsi (migration 0117)
# ---------------------------------------------------------------------------


class ZoomInfo(BaseModel):
    account_id: str
    client_id: str
    status: Literal["unset", "ok", "error"]
    last_error: str | None = None


class VideoMeetingSetup(BaseModel):
    jitsi_base_url: str
    zoom: ZoomInfo | None = None


class VideoMeetingSettings(BaseModel):
    jitsi_base_url: str = Field(default="https://meet.jit.si", max_length=200)
    zoom_account_id: str | None = Field(default=None, max_length=100)
    zoom_client_id: str | None = Field(default=None, max_length=100)
    # Left out to keep the saved secret; the response never includes it.
    zoom_client_secret: str | None = Field(default=None, max_length=200)

    @field_validator("jitsi_base_url")
    @classmethod
    def _jitsi(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if not value.startswith("https://") or any(c in value for c in " ?#"):
            raise ValueError("Use the Jitsi server's https:// address, such as https://meet.jit.si")
        return value

    @field_validator("zoom_account_id", "zoom_client_id", "zoom_client_secret")
    @classmethod
    def _trim(cls, value: str | None) -> str | None:
        return (value or "").strip() or None


async def _video_setup(conn: psycopg.AsyncConnection[Any]) -> VideoMeetingSetup:
    row = await (await conn.execute("select * from video_meeting_setting")).fetchone()
    if row is None:
        return VideoMeetingSetup(jitsi_base_url="https://meet.jit.si")
    zoom = (
        ZoomInfo(
            account_id=row["zoom_account_id"],
            client_id=row["zoom_client_id"],
            status=row["zoom_status"],
            last_error=row["zoom_last_error"],
        )
        if row["zoom_client_id"]
        else None
    )
    return VideoMeetingSetup(jitsi_base_url=row["jitsi_base_url"], zoom=zoom)


@router.get("/video-meetings", response_model=VideoMeetingSetup)
async def video_meeting_setup(conn: Tx, caller: Caller, admin: Admin) -> VideoMeetingSetup:
    _forbidden_for_keys(admin)
    return await _video_setup(conn)


@router.put("/video-meetings", response_model=VideoMeetingSetup)
async def save_video_meetings(
    body: VideoMeetingSettings, conn: Tx, caller: Caller, admin: Admin
) -> VideoMeetingSetup:
    """Save the Jitsi server and the Zoom app. A new Zoom secret is checked with Zoom first."""
    _forbidden_for_keys(admin)
    saved = await (
        await conn.execute("select * from video_meeting_setting for update")
    ).fetchone()
    zoom_fields = (body.zoom_account_id, body.zoom_client_id)
    if any(zoom_fields) and not all(zoom_fields):
        raise HTTPException(422, "Zoom needs both the account ID and the client ID.")
    sealed = saved["zoom_secret_sealed"] if saved else None
    if body.zoom_client_id:
        changed = saved is None or (
            saved["zoom_account_id"], saved["zoom_client_id"]
        ) != zoom_fields
        if body.zoom_client_secret is None and (sealed is None or changed):
            raise HTTPException(422, "Enter the Zoom app's client secret.")
        secret = body.zoom_client_secret or zoom_meetings.open_secret(sealed or "")
        if body.zoom_client_secret or changed:
            try:
                await zoom_meetings.check_credentials(
                    body.zoom_account_id or "", body.zoom_client_id, secret
                )
            except zoom_meetings.ZoomError as exc:
                raise HTTPException(422, str(exc)) from None
            except httpx.TransportError:
                raise HTTPException(
                    502, "Could not reach Zoom to check the app. Try again shortly."
                ) from None
            sealed = zoom_meetings.seal_secret(secret)
    else:
        sealed = None
    await conn.execute(
        """insert into video_meeting_setting
             (org_id, jitsi_base_url, zoom_account_id, zoom_client_id, zoom_secret_sealed,
              zoom_status, zoom_last_error, updated_by)
           values (%s, %s, %s, %s, %s, %s, null, %s)
           on conflict (org_id) do update set
             jitsi_base_url = excluded.jitsi_base_url,
             zoom_account_id = excluded.zoom_account_id,
             zoom_client_id = excluded.zoom_client_id,
             zoom_secret_sealed = excluded.zoom_secret_sealed,
             zoom_status = excluded.zoom_status,
             zoom_last_error = null,
             updated_by = excluded.updated_by""",
        (
            caller.org_id, body.jitsi_base_url, body.zoom_account_id, body.zoom_client_id,
            sealed, "ok" if sealed else "unset", caller.user_id,
        ),
    )
    return await _video_setup(conn)
