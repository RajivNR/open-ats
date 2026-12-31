"""Settings → Careers site: everything an administrator can change about it.

One document, saved whole: the intro, colour and logo from 0058, and the header
image, sections, look, links and search details from 0073. The settings page
edits a copy with a live preview and saves once, so the public page never shows
half an edit.

A custom domain is claimed here and proven by a DNS TXT record, the way single
sign-on domains are. Serving it also needs the domain pointed at this server
and a certificate for it, which is the deployment's job rather than the app's.
"""

from __future__ import annotations

import datetime as dt
import ipaddress
import re
import secrets
import uuid
from typing import Annotated, Any, Literal
from urllib.parse import urlparse

import psycopg
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, field_validator, model_validator

from ats.api.deps import Caller, Tx, require_role
from ats.api.routers import sso_settings
from ats.core import storage
from ats.core.auth import SessionContext
from ats.core.careers_site import (
    MAX_IMAGE_BYTES,
    SOCIAL_KINDS,
    SUFFIXES,
    SectionKind,
    clean_image,
    image_url,
    site_row,
)
from ats.core.email_config import site_address

Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]
router = APIRouter(prefix="/settings/careers-site", tags=["careers design"])

HttpsUrl = Annotated[str, Field(max_length=500, pattern=r"^https://\S+$")]
SocialKind = Literal[
    "linkedin", "x", "instagram", "facebook", "youtube", "tiktok", "github", "glassdoor"
]
DOMAIN = re.compile(r"^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
VERIFY_PREFIX = "_ats-verification"

# Kinds whose content is a list, and what each entry must have.
LISTS: dict[str, str] = {
    "benefits": "a name",
    "values": "a name",
    "team": "a name",
    "testimonials": "a quote",
    "faq": "a question and an answer",
}


def _clean(text: str | None) -> str | None:
    return (text or "").strip() or None


class CareersSectionItem(BaseModel):
    heading: str = Field(default="", max_length=120)
    subheading: str | None = Field(default=None, max_length=120)
    body: str | None = Field(default=None, max_length=1000)
    image_id: uuid.UUID | None = None


class CareersSectionInput(BaseModel):
    kind: SectionKind
    title: str = Field(min_length=1, max_length=120)
    body_md: str | None = Field(default=None, max_length=5000)
    items: list[CareersSectionItem] = Field(default=[], max_length=24)
    is_visible: bool = True

    @model_validator(mode="after")
    def complete(self) -> CareersSectionInput:
        self.title = self.title.strip()
        if not self.title:
            raise ValueError("Every section needs a title.")
        self.body_md = _clean(self.body_md)
        for item in self.items:
            item.heading = item.heading.strip()
            item.subheading = _clean(item.subheading)
            item.body = _clean(item.body)
        if self.kind == "jobs":
            self.body_md, self.items = None, []
        elif self.kind in ("about", "text"):
            self.items = []
            if not self.body_md:
                raise ValueError(f'Write something in "{self.title}", or remove it.')
        else:
            self.body_md = None
            if not self.items:
                raise ValueError(f'Add at least one entry to "{self.title}", or remove it.')
            for item in self.items:
                missing = (
                    not item.body
                    if self.kind == "testimonials"
                    else not item.heading or (self.kind == "faq" and not item.body)
                )
                if missing:
                    raise ValueError(f'Each entry in "{self.title}" needs {LISTS[self.kind]}.')
        return self


class CareersDesign(BaseModel):
    """The whole careers site. Everything here is shown publicly."""

    # From 0058.
    careers_intro: str | None = Field(default=None, max_length=1000)
    brand_color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    logo_url: HttpsUrl | None = None
    # From 0073.
    headline: str | None = Field(default=None, max_length=120)
    logo_image_id: uuid.UUID | None = None
    hero_image_id: uuid.UUID | None = None
    share_image_id: uuid.UUID | None = None
    accent_color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    font: Literal["system", "serif", "humanist", "geometric", "rounded"] = "system"
    theme: Literal["light", "dark", "auto"] = "light"
    button_shape: Literal["rounded", "pill", "square"] = "rounded"
    job_layout: Literal["cards", "list", "grid"] = "cards"
    website_url: HttpsUrl | None = None
    social_links: dict[SocialKind, HttpsUrl] = {}
    footer_text: str | None = Field(default=None, max_length=500)
    meta_title: str | None = Field(default=None, max_length=70)
    meta_description: str | None = Field(default=None, max_length=200)
    custom_domain: str | None = Field(default=None, max_length=300)
    sections: list[CareersSectionInput] = Field(default=[], max_length=50)

    @field_validator("custom_domain")
    @classmethod
    def host_name(cls, value: str | None) -> str | None:
        """Accept what people paste: a URL, a trailing dot, capitals."""
        value = (value or "").strip().lower()
        if not value:
            return None
        if "://" in value:
            value = urlparse(value).hostname or ""
        value = value.split("/")[0].rstrip(".")
        if not DOMAIN.match(value) or len(value) > 253:
            raise ValueError("Enter a domain like jobs.example.com.")
        return value

    @model_validator(mode="after")
    def one_jobs_section(self) -> CareersDesign:
        if sum(section.kind == "jobs" for section in self.sections) > 1:
            raise ValueError("The open roles can only appear once.")
        return self


class DomainStatus(BaseModel):
    domain: str
    # The DNS records to add: the TXT that proves the domain is yours, and
    # where to point it.
    record_name: str
    record_value: str
    points_to: str | None
    verified_at: dt.datetime | None = None


class CareersDesignView(CareersDesign):
    name: str
    slug: str
    domain: DomainStatus | None = None


class CareersImage(BaseModel):
    id: uuid.UUID
    url: str
    width: int
    height: int


def _serving_host(request: Request) -> str | None:
    """The host name a custom domain's CNAME should name, when there is one.

    Without a site address this is whatever the administrator reached us by,
    which on a development machine is an address a CNAME cannot point at.
    """
    base = site_address()
    host = urlparse(base).hostname if base else request.url.hostname
    if not host or host == "localhost":
        return None
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return host
    return None


async def _view(conn: Tx, request: Request) -> CareersDesignView:
    org = await (
        await conn.execute(
            "select id, name, slug, careers_intro, brand_color, logo_url from organization"
            " where id = current_org_id()"
        )
    ).fetchone()
    if org is None:
        raise HTTPException(404, "No organization.")
    row = await site_row(conn, org["id"])
    sections = await (
        await conn.execute(
            "select * from careers_section where org_id = %s order by position", (org["id"],)
        )
    ).fetchall()
    site: dict[str, Any] = dict(row) if row else {}
    domain = None
    if site.get("custom_domain"):
        domain = DomainStatus(
            domain=str(site["custom_domain"]),
            record_name=f"{VERIFY_PREFIX}.{site['custom_domain']}",
            record_value=f"ats-verification={site['domain_token']}",
            points_to=_serving_host(request),
            verified_at=site["domain_verified_at"],
        )
    return CareersDesignView(
        name=org["name"],
        slug=str(org["slug"]),
        careers_intro=org["careers_intro"],
        brand_color=org["brand_color"],
        logo_url=org["logo_url"],
        **{
            key: site[key]
            for key in (
                "headline",
                "logo_image_id",
                "hero_image_id",
                "share_image_id",
                "accent_color",
                "font",
                "theme",
                "button_shape",
                "job_layout",
                "website_url",
                "footer_text",
                "meta_title",
                "meta_description",
            )
            if site.get(key) is not None
        },
        social_links={
            k: v for k, v in (site.get("social_links") or {}).items() if k in SOCIAL_KINDS
        },
        custom_domain=str(site["custom_domain"]) if site.get("custom_domain") else None,
        sections=[
            CareersSectionInput.model_construct(
                kind=s["kind"],
                title=s["title"],
                body_md=s["body_md"],
                items=[CareersSectionItem(**item) for item in s["items"] or []],
                is_visible=s["is_visible"],
            )
            for s in sections
        ],
        domain=domain,
    )


@router.get("", response_model=CareersDesignView)
async def get_design(request: Request, conn: Tx, caller: Caller, admin: Admin) -> CareersDesignView:
    return await _view(conn, request)


@router.put("", response_model=CareersDesignView)
async def save_design(
    body: CareersDesign, request: Request, conn: Tx, caller: Caller, admin: Admin
) -> CareersDesignView:
    images = {body.logo_image_id, body.hero_image_id, body.share_image_id} | {
        item.image_id for section in body.sections for item in section.items
    }
    images.discard(None)
    if images:
        found = await (
            await conn.execute("select id from careers_asset where id = any(%s)", (list(images),))
        ).fetchall()
        if len(found) != len(images):
            raise HTTPException(422, "One of the images is no longer available. Upload it again.")

    serving = _serving_host(request)
    if body.custom_domain and body.custom_domain == serving:
        raise HTTPException(422, "That is this server's own address. Use a domain of your own.")

    await conn.execute(
        "update organization set careers_intro=%s, brand_color=%s, logo_url=%s"
        " where id = current_org_id()",
        (
            _clean(body.careers_intro),
            body.brand_color.lower() if body.brand_color else None,
            body.logo_url,
        ),
    )

    existing = await site_row(conn, caller.org_id)
    same_domain = existing is not None and existing["custom_domain"] == body.custom_domain
    token = (
        existing["domain_token"]
        if same_domain and existing is not None
        else (secrets.token_urlsafe(24) if body.custom_domain else None)
    )
    verified = existing["domain_verified_at"] if same_domain and existing is not None else None
    values = (
        _clean(body.headline),
        body.logo_image_id,
        body.hero_image_id,
        body.share_image_id,
        body.accent_color.lower() if body.accent_color else None,
        body.font,
        body.theme,
        body.button_shape,
        body.job_layout,
        body.website_url,
        Jsonb(dict(body.social_links)),
        _clean(body.footer_text),
        _clean(body.meta_title),
        _clean(body.meta_description),
        body.custom_domain,
        token,
        verified,
        caller.user_id,
    )
    await conn.execute(
        """
        insert into careers_site (
          org_id, headline, logo_image_id, hero_image_id, share_image_id, accent_color,
          font, theme, button_shape, job_layout, website_url, social_links, footer_text,
          meta_title, meta_description, custom_domain, domain_token, domain_verified_at,
          updated_by)
        values (current_org_id(), %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s)
        on conflict (org_id) do update set
          headline = excluded.headline, logo_image_id = excluded.logo_image_id,
          hero_image_id = excluded.hero_image_id, share_image_id = excluded.share_image_id,
          accent_color = excluded.accent_color, font = excluded.font, theme = excluded.theme,
          button_shape = excluded.button_shape, job_layout = excluded.job_layout,
          website_url = excluded.website_url, social_links = excluded.social_links,
          footer_text = excluded.footer_text, meta_title = excluded.meta_title,
          meta_description = excluded.meta_description, custom_domain = excluded.custom_domain,
          domain_token = excluded.domain_token, domain_verified_at = excluded.domain_verified_at,
          updated_by = excluded.updated_by
        """,
        values,
    )

    await conn.execute("delete from careers_section where org_id = current_org_id()")
    for position, section in enumerate(body.sections):
        await conn.execute(
            "insert into careers_section"
            " (org_id, kind, title, body_md, items, position, is_visible)"
            " values (current_org_id(), %s, %s, %s, %s, %s, %s)",
            (
                section.kind,
                section.title,
                section.body_md,
                Jsonb([item.model_dump(mode="json", exclude_none=True) for item in section.items]),
                position,
                section.is_visible,
            ),
        )

    await _forget_unused_images(conn)
    return await _view(conn, request)


async def _forget_unused_images(conn: Tx) -> None:
    """Remove images nothing uses any more.

    Only those a day old: a newer one may belong to an edit still open in
    somebody's settings page, uploaded but not yet saved.
    """
    removed = await (
        await conn.execute(
            """
            delete from careers_asset a
             where a.created_at < now() - interval '1 day'
               and not exists (
                 select 1 from careers_site s
                  where a.id in (s.logo_image_id, s.hero_image_id, s.share_image_id))
               and not exists (
                 select 1 from careers_section s, jsonb_array_elements(s.items) item
                  where item->>'image_id' = a.id::text)
            returning a.storage_key
            """
        )
    ).fetchall()
    store = storage.get_storage()
    for key in {row["storage_key"] for row in removed}:
        still_used = await (
            await conn.execute("select 1 from careers_asset where storage_key = %s", (key,))
        ).fetchone()
        if still_used is None:
            await store.delete(key)


@router.post("/images", response_model=CareersImage, status_code=status.HTTP_201_CREATED)
async def upload_image(
    file: Annotated[UploadFile, File(description="A PNG, JPEG or WebP image.")],
    conn: Tx,
    caller: Caller,
    admin: Admin,
) -> CareersImage:
    data = await file.read(MAX_IMAGE_BYTES + 1)
    if not data:
        raise HTTPException(422, "That file is empty.")
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "Keep images under 5MB.")
    try:
        image = clean_image(data)
    except ValueError as exc:
        raise HTTPException(415, str(exc)) from None

    digest = storage.checksum(image.data)
    key = storage.content_key(
        f"{caller.org_id}/careers", digest, "image" + SUFFIXES[image.content_type]
    )
    store = storage.get_storage()
    if not await store.exists(key):
        await store.put(key, image.data, image.content_type)
    row = await (
        await conn.execute(
            "insert into careers_asset (org_id, storage_key, content_type, byte_size, width,"
            " height, checksum_sha256, uploaded_by)"
            " values (current_org_id(), %s, %s, %s, %s, %s, %s, %s) returning id",
            (
                key,
                image.content_type,
                len(image.data),
                image.width,
                image.height,
                digest,
                caller.user_id,
            ),
        )
    ).fetchone()
    assert row is not None
    return CareersImage(
        id=row["id"], url=image_url(row["id"]) or "", width=image.width, height=image.height
    )


@router.post("/domain/verify", response_model=CareersDesignView)
async def verify_domain(
    request: Request, conn: Tx, caller: Caller, admin: Admin
) -> CareersDesignView:
    row = await site_row(conn, caller.org_id)
    if row is None or not row["custom_domain"]:
        raise HTTPException(404, "Add a domain and save before verifying it.")
    if row["domain_verified_at"] is None:
        name = f"{VERIFY_PREFIX}.{row['custom_domain']}"
        value = f"ats-verification={row['domain_token']}"
        if value not in await sso_settings.lookup_txt(name):
            raise HTTPException(
                422,
                f"No TXT record at {name} with the value {value} yet. DNS changes can take a"
                " while to appear; try again in a few minutes.",
            )
        try:
            async with conn.transaction():
                await conn.execute(
                    "update careers_site set domain_verified_at = now() where id = %s",
                    (row["id"],),
                )
        except psycopg.errors.UniqueViolation:
            raise HTTPException(
                409, "Another organization already serves its careers site at that domain."
            ) from None
    return await _view(conn, request)
