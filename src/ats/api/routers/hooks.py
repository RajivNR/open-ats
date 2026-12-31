"""REST hooks for Zapier, Make and n8n: subscribe to an event, and stop.

Zapier's instant triggers subscribe when a Zap is turned on and unsubscribe
when it is turned off. These endpoints let an API key do that, which the
webhooks screen deliberately does not (an integration should not administer
the organization's other webhooks): a hook made here is an ordinary webhook
endpoint, marked as made by a connector, and only those can be removed here.

Deliveries are the same signed webhook events as every endpoint gets, so the
connector receives exactly what the webhooks guide documents.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from ats.api.deps import Caller, Tx, require_role
from ats.api.routers.integrations import EVENT_DESCRIPTIONS, EventInfo
from ats.core.auth import SessionContext
from ats.core.webhooks import EVENT_TYPES, UnsafeWebhookUrl, check_destination, new_secret

router = APIRouter(prefix="/hooks", tags=["hooks"])
Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]
CONNECTOR_MARK = "Connector:"


class Subscribe(BaseModel):
    target_url: str = Field(min_length=10, max_length=2000)
    event: str = Field(max_length=60)
    # Who is subscribing, shown on the webhooks screen: "Zapier", "Make", "n8n".
    connector: str = Field(default="Zapier", min_length=1, max_length=40)


class Subscribed(BaseModel):
    id: uuid.UUID
    event: str
    target_url: str


@router.get("/events", response_model=list[EventInfo])
async def hook_events(caller: Caller) -> list[EventInfo]:
    """The events a connector can subscribe to."""
    return [EventInfo(type=t, description=EVENT_DESCRIPTIONS[t]) for t in EVENT_TYPES]


@router.post("", response_model=Subscribed, status_code=201)
async def subscribe(body: Subscribe, conn: Tx, caller: Caller, admin: Admin) -> Subscribed:
    if body.event not in EVENT_TYPES:
        raise HTTPException(422, f"Unknown event {body.event!r}. See /api/hooks/events.")
    try:
        await check_destination(body.target_url)
    except UnsafeWebhookUrl as exc:
        raise HTTPException(422, str(exc)) from None
    row = await (
        await conn.execute(
            "insert into webhook_endpoint (org_id, url, description, events, secret, created_by)"
            " values (%s, %s, %s, %s, %s, %s) returning id",
            (
                caller.org_id,
                body.target_url,
                f"{CONNECTOR_MARK} {body.connector.strip()} · {body.event}",
                [body.event],
                new_secret(),
                caller.user_id,
            ),
        )
    ).fetchone()
    assert row is not None
    return Subscribed(id=row["id"], event=body.event, target_url=body.target_url)


@router.delete("/{hook_id}", status_code=204)
async def unsubscribe(hook_id: uuid.UUID, conn: Tx, caller: Caller, admin: Admin) -> Response:
    """Stop a hook a connector made. Webhooks made on the webhooks screen are left alone."""
    updated = await (
        await conn.execute(
            "update webhook_endpoint set is_active = false"
            " where id = %s and description like %s returning id",
            (hook_id, f"{CONNECTOR_MARK}%"),
        )
    ).fetchone()
    if updated is None:
        raise HTTPException(404, "No such connector hook.")
    return Response(status_code=204)


def _sample(event: str) -> dict[str, Any]:
    """What a delivery of this event looks like, for a connector's set-up screen."""
    stage = {"id": "01900000-0000-7000-8000-0000000000a2", "name": "Interview", "kind": "interview"}
    data: dict[str, Any]
    if event == "candidate.erased":
        data = {"candidate_id": "01900000-0000-7000-8000-0000000000c1"}
    elif event == "onboarding.started":
        data = {
            "onboarding_id": "01900000-0000-7000-8000-0000000000b2",
            "offer_id": "01900000-0000-7000-8000-0000000000b3",
            "application_id": "01900000-0000-7000-8000-0000000000a1",
            "candidate_id": "01900000-0000-7000-8000-0000000000c1",
            "job_id": "01900000-0000-7000-8000-0000000000b1",
            "start_date": dt.date.today().isoformat(),
        }
    else:
        data = {
            "decision_id": "01900000-0000-7000-8000-0000000000d1",
            "application_id": "01900000-0000-7000-8000-0000000000a1",
            "candidate_id": "01900000-0000-7000-8000-0000000000c1",
            "job_id": "01900000-0000-7000-8000-0000000000b1",
            "status": "hired" if event == "application.hired" else "active",
            "from_stage": None if event == "application.created" else stage,
            "to_stage": stage if event == "application.stage_changed" else None,
            "reason_code": "not_a_fit" if event == "application.rejected" else None,
            "automated": False,
        }
    return {
        "id": "01900000-0000-7000-8000-0000000000e1",
        "type": event,
        "created_at": dt.datetime.now(dt.UTC).isoformat(),
        "organization_id": "01900000-0000-7000-8000-0000000000f1",
        "data": data,
    }


@router.get("/sample/{event}", response_model=list[dict[str, Any]])
async def sample(event: str, caller: Caller) -> list[dict[str, Any]]:
    if event not in EVENT_TYPES:
        raise HTTPException(404, "Unknown event.")
    return [_sample(event)]
