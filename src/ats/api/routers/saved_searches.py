"""Saved candidate searches (migration 0093).

Each person keeps their own, under a name, with an optional daily email when
new people match. "New" on the page means added, or applied to anything,
since its owner last opened it; the email counts from the last email.
"""

from __future__ import annotations

import datetime as dt
import uuid

import psycopg
from fastapi import APIRouter, HTTPException, Response, status
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, field_validator

from ats.api.deps import Caller, Tx
from ats.core import search
from ats.core.saved_searches import SavedFilters, search_filters

router = APIRouter(prefix="/saved-searches", tags=["candidates"])

NAME_TAKEN = "You already have a saved search with that name."


class SavedSearch(BaseModel):
    id: uuid.UUID
    name: str
    filters: SavedFilters
    alert: bool
    # Added or applied since it was last opened.
    new_count: int
    last_viewed_at: dt.datetime
    created_at: dt.datetime


class SavedSearchInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    filters: SavedFilters
    alert: bool = False

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Give the search a name.")
        return value


class SavedSearchPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    filters: SavedFilters | None = None
    alert: bool | None = None


class SavedSearchOpened(BaseModel):
    filters: SavedFilters
    # The previous visit: what counts as new on this one.
    new_since: dt.datetime


async def _with_counts(conn: Tx, rows: list[dict[str, object]]) -> list[SavedSearch]:
    found = []
    for row in rows:
        # A search naming something since deleted counts nothing rather than
        # failing the list; the savepoint keeps the transaction usable.
        try:
            async with conn.transaction():
                result = await search.search(
                    conn,
                    search_filters(
                        row["filters"],  # type: ignore[arg-type]
                        new_since=row["last_viewed_at"],  # type: ignore[arg-type]
                        limit=1,
                    ),
                )
            new = result.total
        except (ValueError, psycopg.Error):
            new = 0
        found.append(SavedSearch(**{**row, "new_count": new}))  # type: ignore[arg-type]
    return found


async def _row(conn: Tx, saved_id: uuid.UUID) -> dict[str, object]:
    row = await (
        await conn.execute(
            "select id, name, filters, alert, last_viewed_at, created_at from saved_search"
            " where id = %s",
            (saved_id,),
        )
    ).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such saved search.")
    return dict(row)


@router.get("", response_model=list[SavedSearch])
async def list_saved(conn: Tx, caller: Caller) -> list[SavedSearch]:
    rows = await (
        await conn.execute(
            "select id, name, filters, alert, last_viewed_at, created_at from saved_search"
            " order by lower(name)"
        )
    ).fetchall()
    return await _with_counts(conn, [dict(row) for row in rows])


@router.post("", response_model=SavedSearch, status_code=201)
async def save_search(body: SavedSearchInput, conn: Tx, caller: Caller) -> SavedSearch:
    try:
        created = await (
            await conn.execute(
                "insert into saved_search (org_id, user_id, name, filters, alert)"
                " values (%s, %s, %s, %s, %s) returning id",
                (caller.org_id, caller.user_id, body.name,
                 Jsonb(body.filters.model_dump(mode="json", exclude_none=True)), body.alert),
            )
        ).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(status.HTTP_409_CONFLICT, NAME_TAKEN) from None
    assert created is not None
    [saved] = await _with_counts(conn, [await _row(conn, created["id"])])
    return saved


@router.patch("/{saved_id}", response_model=SavedSearch)
async def change_search(
    saved_id: uuid.UUID, body: SavedSearchPatch, conn: Tx, caller: Caller
) -> SavedSearch:
    await _row(conn, saved_id)
    name = body.name.strip() if body.name is not None else None
    if body.name is not None and not name:
        raise HTTPException(422, "Give the search a name.")
    filters = (
        Jsonb(body.filters.model_dump(mode="json", exclude_none=True))
        if body.filters is not None else None
    )
    try:
        await conn.execute(
            "update saved_search set name = coalesce(%s, name), filters = coalesce(%s, filters),"
            " alert = coalesce(%s, alert), updated_at = now(),"
            # Turning the email on starts counting from now, not from the start.
            " last_alerted_at = case when %s and not alert then now() else last_alerted_at end"
            " where id = %s",
            (name, filters, body.alert, bool(body.alert), saved_id),
        )
    except psycopg.errors.UniqueViolation:
        raise HTTPException(status.HTTP_409_CONFLICT, NAME_TAKEN) from None
    [saved] = await _with_counts(conn, [await _row(conn, saved_id)])
    return saved


@router.post("/{saved_id}/open", response_model=SavedSearchOpened)
async def open_search(saved_id: uuid.UUID, conn: Tx, caller: Caller) -> SavedSearchOpened:
    """Its filters, and when it was last opened; from now, nothing in it is new."""
    row = await _row(conn, saved_id)
    await conn.execute("update saved_search set last_viewed_at = now() where id = %s", (saved_id,))
    return SavedSearchOpened(filters=SavedFilters.model_validate(row["filters"]),
                  new_since=row["last_viewed_at"])  # type: ignore[arg-type]


@router.delete("/{saved_id}", status_code=204)
async def delete_search(saved_id: uuid.UUID, conn: Tx, caller: Caller) -> Response:
    await _row(conn, saved_id)
    await conn.execute("delete from saved_search where id = %s", (saved_id,))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
