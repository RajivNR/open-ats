"""SCIM 2.0 user provisioning (RFC 7643, RFC 7644), at /api/scim/v2.

Identity providers such as Okta, Microsoft Entra ID and Google add, change and
deactivate team members here, with the organization's SCIM token as a bearer
token (migration 0109). Users are the only resource: roles stay with openATS, so a
person added here gets the role chosen for SCIM and an administrator changes
it in Settings → Team. Groups are listed as empty, which providers accept.

Providers differ in small ways, which are allowed for here:
- Entra ID sends PATCH values as strings ("False") and op names capitalised
  ("Replace"); Okta sends booleans and a value object without a path.
- Filters are `userName eq "..."` or `externalId eq "..."`, which is what both
  send to find someone before adding them.
- DELETE deactivates, as does `active: false`: the hiring record keeps its
  people.
"""

from __future__ import annotations

import datetime as dt
import re
import secrets
import uuid
from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response

from ats.core.auth import token_hash
from ats.core.email_config import site_address
from ats.db import unscoped_tx

# Not in the OpenAPI document: SCIM has its own schema, token and media type.
router = APIRouter(prefix="/scim/v2", tags=["scim"], include_in_schema=False)

TOKEN_PREFIX = "scim_"
USER_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:User"
LIST_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:ListResponse"
ERROR_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:Error"
PATCH_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:PatchOp"
MEDIA_TYPE = "application/scim+json"
_FILTER = re.compile(
    r"^\s*(userName|externalId|emails(?:\.value)?|emails\[type eq \"work\"\]\.value)"
    r'\s+eq\s+"([^"]*)"\s*$',
    re.IGNORECASE,
)
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def new_token() -> tuple[str, str]:
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    return token, token[: len(TOKEN_PREFIX) + 6]


class ScimError(Exception):
    def __init__(self, status: int, detail: str, scim_type: str | None = None) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.scim_type = scim_type


def scim_response(body: Any, status: int = 200) -> JSONResponse:
    return JSONResponse(body, status_code=status, media_type=MEDIA_TYPE)


def error_response(error: ScimError) -> JSONResponse:
    body: dict[str, Any] = {
        "schemas": [ERROR_SCHEMA],
        "status": str(error.status),
        "detail": error.detail,
    }
    if error.scim_type:
        body["scimType"] = error.scim_type
    return scim_response(body, error.status)


async def scim_org(request: Request) -> tuple[uuid.UUID, str]:
    """The organization and default role of the bearer token, or a 401."""
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not value.startswith(TOKEN_PREFIX):
        raise ScimError(401, "Send the organization's SCIM token as a bearer token.")
    async with unscoped_tx(authentication=True) as conn:
        row = await (
            await conn.execute("select * from scim_auth(%s)", (token_hash(value.strip()),))
        ).fetchone()
    if row is None:
        raise ScimError(401, "That SCIM token is not valid. Make a new one under Integrations.")
    return uuid.UUID(str(row["org_id"])), str(row["default_role"])


Org = Annotated[tuple[uuid.UUID, str], Depends(scim_org)]


def _base() -> str:
    return (site_address() or "") + "/api/scim/v2"


def _iso(value: dt.datetime) -> str:
    return value.astimezone(dt.UTC).isoformat().replace("+00:00", "Z")


def _user(row: dict[str, Any]) -> dict[str, Any]:
    parts = (row["full_name"] or "").split()
    name: dict[str, Any] = {"formatted": row["full_name"]}
    if parts:
        name["givenName"] = " ".join(parts[:-1]) or parts[0]
        if len(parts) > 1:
            name["familyName"] = parts[-1]
    body: dict[str, Any] = {
        "schemas": [USER_SCHEMA],
        "id": str(row["user_id"]),
        "userName": row["email"],
        "name": name,
        "displayName": row["full_name"],
        "emails": [{"value": row["email"], "type": "work", "primary": True}],
        "active": row["active"],
        "meta": {
            "resourceType": "User",
            "created": _iso(row["created_at"]),
            "lastModified": _iso(row["updated_at"]),
            "location": f"{_base()}/Users/{row['user_id']}",
        },
    }
    if row["external_id"]:
        body["externalId"] = row["external_id"]
    return body


async def _find(
    org: uuid.UUID,
    *,
    user: uuid.UUID | None = None,
    email: str | None = None,
    external_id: str | None = None,
    offset: int = 0,
    limit: int = 100,
) -> list[dict[str, Any]]:
    async with unscoped_tx() as conn:
        rows = await (
            await conn.execute(
                "select * from scim_users(%s, %s, %s, %s, %s, %s)",
                (org, user, email, external_id, offset, limit),
            )
        ).fetchall()
    return [dict(row) for row in rows]


async def _one(org: uuid.UUID, user_id: str) -> dict[str, Any]:
    try:
        user = uuid.UUID(user_id)
    except ValueError:
        raise ScimError(404, "No such user.") from None
    rows = await _find(org, user=user, limit=1)
    if not rows:
        raise ScimError(404, "No such user.")
    return rows[0]


def _bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in ("true", "false"):
        return value.strip().lower() == "true"
    raise ScimError(400, "active must be true or false.", "invalidValue")


def _fields(resource: dict[str, Any]) -> dict[str, Any]:
    """Email, full name, active and external id from a User resource (or part of one)."""
    out: dict[str, Any] = {}
    email = resource.get("userName")
    for item in resource.get("emails") or []:
        if isinstance(item, dict) and item.get("value") and (item.get("primary") or not email):
            email = item["value"]
    if email is not None:
        email = str(email).strip().lower()
        if not _EMAIL.fullmatch(email):
            raise ScimError(400, "userName must be an email address.", "invalidValue")
        out["email"] = email
    raw_name = resource.get("name")
    name: dict[str, Any] = raw_name if isinstance(raw_name, dict) else {}
    full = (
        name.get("formatted")
        or " ".join(p for p in (name.get("givenName"), name.get("familyName")) if p)
        or resource.get("displayName")
    )
    if full:
        out["full_name"] = str(full).strip()[:200]
    if "active" in resource:
        out["active"] = _bool(resource["active"])
    if resource.get("externalId"):
        out["external_id"] = str(resource["externalId"])[:300]
    return out


def _patch_fields(operations: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    names: dict[str, str] = {}
    for operation in operations:
        op = str(operation.get("op", "")).lower()
        if op == "remove":
            continue
        if op not in ("add", "replace"):
            raise ScimError(400, f"Unsupported operation {operation.get('op')!r}.", "invalidSyntax")
        path = str(operation.get("path") or "")
        value = operation.get("value")
        if not path:
            if not isinstance(value, dict):
                raise ScimError(
                    400, "A patch without a path needs an object value.", "invalidSyntax"
                )
            # Okta also sends dotted keys such as "name.givenName" in the value.
            flat = {k: v for k, v in value.items() if "." not in k}
            for key, part in value.items():
                if key.startswith("name."):
                    names[key.split(".", 1)[1]] = str(part)
            out.update(_fields(flat))
            continue
        key = path.lower()
        if key == "active":
            out["active"] = _bool(value)
        elif key in ("username", 'emails[type eq "work"].value', "emails"):
            out.update(
                _fields(
                    {
                        "userName": value if not isinstance(value, list) else None,
                        "emails": value if isinstance(value, list) else [],
                    }
                )
            )
        elif key == "displayname":
            out["full_name"] = str(value).strip()[:200]
        elif key in ("name.givenname", "name.familyname", "name.formatted"):
            names[path.split(".", 1)[1]] = str(value)
        elif key == "name" and isinstance(value, dict):
            names.update({k: str(v) for k, v in value.items()})
        elif key == "externalid":
            out["external_id"] = str(value)[:300]
    if names:
        full = names.get("formatted") or " ".join(
            p for p in (names.get("givenName"), names.get("familyName")) if p
        )
        if full:
            out["full_name"] = full.strip()[:200]
    return out


async def _update(org: uuid.UUID, user_id: str, fields: dict[str, Any]) -> JSONResponse:
    row = await _one(org, user_id)
    try:
        async with unscoped_tx() as conn:
            await conn.execute(
                "select scim_update_user(%s, %s, %s, %s, %s, %s)",
                (
                    org,
                    row["user_id"],
                    fields.get("email"),
                    fields.get("full_name"),
                    fields.get("active"),
                    fields.get("external_id"),
                ),
            )
    except psycopg.errors.UniqueViolation:
        raise ScimError(409, "Another account already uses that email.", "uniqueness") from None
    except psycopg.errors.RestrictViolation:
        raise ScimError(400, "The organization must keep at least one active owner.") from None
    return scim_response(_user(await _one(org, user_id)))


# ---------------------------------------------------------------------------


@router.get("/ServiceProviderConfig")
async def service_provider_config(org: Org) -> JSONResponse:
    return scim_response(
        {
            "schemas": ["urn:ietf:params:scim:schemas:core:2.0:ServiceProviderConfig"],
            "patch": {"supported": True},
            "bulk": {"supported": False, "maxOperations": 0, "maxPayloadSize": 0},
            "filter": {"supported": True, "maxResults": 200},
            "changePassword": {"supported": False},
            "sort": {"supported": False},
            "etag": {"supported": False},
            "authenticationSchemes": [
                {
                    "type": "oauthbearertoken",
                    "name": "Bearer token",
                    "primary": True,
                    "description": "The SCIM token made under Integrations in openATS.",
                }
            ],
        }
    )


@router.get("/ResourceTypes")
async def resource_types(org: Org) -> JSONResponse:
    return scim_response(
        {
            "schemas": [LIST_SCHEMA],
            "totalResults": 1,
            "Resources": [
                {
                    "schemas": ["urn:ietf:params:scim:schemas:core:2.0:ResourceType"],
                    "id": "User",
                    "name": "User",
                    "endpoint": "/Users",
                    "schema": USER_SCHEMA,
                }
            ],
        }
    )


@router.get("/Users")
async def list_users(
    org: Org,
    filter: str | None = None,
    startIndex: int = 1,
    count: int = 100,  # noqa: A002, N803
) -> JSONResponse:
    email = external_id = None
    if filter:
        match = _FILTER.match(filter)
        if not match:
            raise ScimError(
                400, 'Filter by userName eq "..." or externalId eq "...".', "invalidFilter"
            )
        if match.group(1).lower() == "externalid":
            external_id = match.group(2)
        else:
            email = match.group(2).lower()
    start = max(1, startIndex)
    rows = await _find(
        org[0],
        email=email,
        external_id=external_id,
        offset=start - 1,
        limit=max(0, min(count, 200)),
    )
    total = int(rows[0]["total"]) if rows else 0
    if not rows and start > 1:
        total = len(await _find(org[0], email=email, external_id=external_id, limit=200))
    return scim_response(
        {
            "schemas": [LIST_SCHEMA],
            "totalResults": total,
            "startIndex": start,
            "itemsPerPage": len(rows),
            "Resources": [_user(row) for row in rows],
        }
    )


@router.get("/Users/{user_id}")
async def get_user(user_id: str, org: Org) -> JSONResponse:
    return scim_response(_user(await _one(org[0], user_id)))


@router.post("/Users")
async def create_user(request: Request, org: Org) -> JSONResponse:
    body = await request.json()
    fields = _fields(body)
    if "email" not in fields:
        raise ScimError(400, "userName, an email address, is required.", "invalidValue")
    try:
        async with unscoped_tx() as conn:
            row = await (
                await conn.execute(
                    "select scim_create_user(%s, %s, %s, %s, %s, %s) as id",
                    (
                        org[0],
                        fields["email"],
                        fields.get("full_name") or fields["email"],
                        fields.get("active", True),
                        fields.get("external_id"),
                        org[1],
                    ),
                )
            ).fetchone()
    except psycopg.errors.UniqueViolation:
        raise ScimError(409, "That person is already a member.", "uniqueness") from None
    assert row is not None
    return scim_response(_user(await _one(org[0], str(row["id"]))), 201)


@router.put("/Users/{user_id}")
async def replace_user(user_id: str, request: Request, org: Org) -> JSONResponse:
    return await _update(org[0], user_id, _fields(await request.json()))


@router.patch("/Users/{user_id}")
async def patch_user(user_id: str, request: Request, org: Org) -> JSONResponse:
    body = await request.json()
    operations = body.get("Operations") or body.get("operations")
    if not isinstance(operations, list):
        raise ScimError(400, "A PATCH needs Operations.", "invalidSyntax")
    return await _update(org[0], user_id, _patch_fields(operations))


@router.delete("/Users/{user_id}", status_code=204)
async def delete_user(user_id: str, org: Org) -> Response:
    """Deactivates rather than deletes: the hiring record keeps who did what."""
    await _update(org[0], user_id, {"active": False})
    return Response(status_code=204)


@router.get("/Groups")
async def list_groups(org: Org) -> JSONResponse:
    # Roles are set in openATS; providers that look for groups find none.
    return scim_response(
        {
            "schemas": [LIST_SCHEMA],
            "totalResults": 0,
            "startIndex": 1,
            "itemsPerPage": 0,
            "Resources": [],
        }
    )
