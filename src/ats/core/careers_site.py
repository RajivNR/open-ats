"""How an organization's careers site looks, and the images it shows.

Set by an administrator in Settings (see migration 0073), read by the public
careers pages and by the server when it writes a careers page's <head>.

Images are re-encoded on upload rather than stored as sent. A photo straight
from a phone carries its EXIF block, which can include where it was taken, and
a team photo on a public page is no place for that. Re-encoding also turns the
camera's rotation flag into real pixels and caps the size, so a 12-megapixel
banner does not become every candidate's download.
"""

from __future__ import annotations

import io
import uuid
from typing import Any, Literal

from PIL import Image, ImageOps, UnidentifiedImageError
from psycopg.rows import DictRow
from pydantic import BaseModel

from ats.db import Conn, public_tx, unscoped_tx

MAX_IMAGE_BYTES = 5 * 1024 * 1024
# Wide enough for a full-width banner on a large screen at twice the density.
MAX_IMAGE_EDGE = 2400
# Pillow refuses far larger images as decompression bombs; this is tighter,
# because nobody needs a 100-megapixel logo.
MAX_IMAGE_PIXELS = 40_000_000

FORMATS = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}
SUFFIXES = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}

SectionKind = Literal["jobs", "about", "benefits", "values", "team", "testimonials", "faq", "text"]
# The profiles a footer can link to, in the order the footer lists them.
SOCIAL_KINDS = (
    "linkedin",
    "x",
    "instagram",
    "facebook",
    "youtube",
    "tiktok",
    "github",
    "glassdoor",
)


class CleanImage(BaseModel):
    data: bytes
    content_type: str
    width: int
    height: int


def clean_image(data: bytes) -> CleanImage:
    """The upload as a PNG, JPEG or WebP without its metadata, or ValueError."""
    try:
        with Image.open(io.BytesIO(data)) as probe:
            kind = probe.format
            if kind not in FORMATS:
                raise ValueError("Upload a PNG, JPEG or WebP image.")
            if probe.width * probe.height > MAX_IMAGE_PIXELS:
                raise ValueError("That image is too large. Keep it under 40 megapixels.")
            probe.load()
            image = ImageOps.exif_transpose(probe)
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError):
        raise ValueError("Upload a PNG, JPEG or WebP image.") from None

    if max(image.size) > MAX_IMAGE_EDGE:
        image.thumbnail((MAX_IMAGE_EDGE, MAX_IMAGE_EDGE))

    out = io.BytesIO()
    if kind == "JPEG":
        if image.mode not in ("RGB", "L"):
            image = image.convert("RGB")
        image.save(out, "JPEG", quality=88, optimize=True)
    elif kind == "WEBP":
        image.save(out, "WEBP", quality=88)
    else:
        if image.mode not in ("RGB", "RGBA", "L", "LA", "P"):
            image = image.convert("RGBA")
        image.save(out, "PNG", optimize=True)
    # Saving without passing exif= or pnginfo= is what drops the metadata.
    return CleanImage(
        data=out.getvalue(), content_type=FORMATS[kind], width=image.width, height=image.height
    )


def image_url(asset_id: uuid.UUID | str | None) -> str | None:
    return f"/api/careers/images/{asset_id}" if asset_id else None


class PublicSectionItem(BaseModel):
    """A benefit, a value, a person, a quote or a question and its answer."""

    heading: str
    subheading: str | None = None
    body: str | None = None
    image_url: str | None = None


class PublicSection(BaseModel):
    kind: SectionKind
    title: str
    body_md: str | None = None
    items: list[PublicSectionItem] = []


class PublicSocialLink(BaseModel):
    kind: str
    url: str


class PublicSite(BaseModel):
    headline: str | None = None
    hero_image_url: str | None = None
    accent_color: str | None = None
    font: str = "system"
    theme: str = "light"
    button_shape: str = "rounded"
    job_layout: str = "cards"
    website_url: str | None = None
    social_links: list[PublicSocialLink] = []
    footer_text: str | None = None
    # The browser tab's title as the candidate moves between pages.
    meta_title: str | None = None
    # Visible sections in page order. Without a 'jobs' section the roles come first.
    sections: list[PublicSection] = []


def social_list(links: dict[str, Any] | None) -> list[PublicSocialLink]:
    links = links or {}
    return [
        PublicSocialLink(kind=kind, url=str(links[kind]))
        for kind in SOCIAL_KINDS
        if isinstance(links.get(kind), str) and links[kind]
    ]


async def site_row(conn: Conn, org_id: uuid.UUID) -> DictRow | None:
    return await (
        await conn.execute("select * from careers_site where org_id = %s", (org_id,))
    ).fetchone()


async def section_rows(conn: Conn, org_id: uuid.UUID) -> list[DictRow]:
    return await (
        await conn.execute(
            "select * from careers_section where org_id = %s order by position", (org_id,)
        )
    ).fetchall()


def public_items(items: list[dict[str, Any]]) -> list[PublicSectionItem]:
    return [
        PublicSectionItem(
            heading=item.get("heading") or "",
            subheading=item.get("subheading") or None,
            body=item.get("body") or None,
            image_url=image_url(item.get("image_id")),
        )
        for item in items
    ]


async def public_site(conn: Conn, org_id: uuid.UUID) -> tuple[PublicSite, DictRow | None]:
    """The site as a candidate sees it, and the stored row for the few callers
    (the logo, the page's search details) that need more than that."""
    row = await site_row(conn, org_id)
    sections = [
        PublicSection(
            kind=section["kind"],
            title=section["title"],
            body_md=section["body_md"],
            items=public_items(section["items"] or []),
        )
        for section in await section_rows(conn, org_id)
        if section["is_visible"]
    ]
    if row is None:
        return PublicSite(sections=sections), None
    return (
        PublicSite(
            headline=row["headline"],
            hero_image_url=image_url(row["hero_image_id"]),
            accent_color=row["accent_color"],
            font=row["font"],
            theme=row["theme"],
            button_shape=row["button_shape"],
            job_layout=row["job_layout"],
            website_url=row["website_url"],
            social_links=social_list(row["social_links"]),
            footer_text=row["footer_text"],
            meta_title=row["meta_title"],
            sections=sections,
        ),
        row,
    )


class PublicOrg(BaseModel):
    name: str
    slug: str
    # Set by an administrator in Settings: see migration 0058.
    careers_intro: str | None = None
    brand_color: str | None = None
    logo_url: str | None = None
    # Everything else about the page's look and content: see migration 0073.
    site: PublicSite = PublicSite()


async def public_org(conn: Conn, org: dict[str, Any]) -> PublicOrg:
    site, row = await public_site(conn, org["org_id"])
    return PublicOrg(
        name=org["name"],
        slug=str(org["slug"]),
        careers_intro=org.get("careers_intro"),
        brand_color=org.get("brand_color"),
        # An uploaded logo wins over a link to one.
        logo_url=image_url(row["logo_image_id"] if row else None) or org.get("logo_url"),
        site=site,
    )


async def brand_for_org(org_id: uuid.UUID) -> PublicOrg | None:
    """The organization's careers look, for the other pages a candidate, referee
    or person contacted opens (scheduling, references, the survey, the portal,
    offer signing): theirs, not openATS's. Only what the careers site already
    publishes, read in that organization's public scope whatever the caller's."""
    async with public_tx(org_id) as conn:
        org = await (
            await conn.execute(
                "select id as org_id, name, slug, careers_intro, brand_color, logo_url"
                " from organization where id = %s",
                (org_id,),
            )
        ).fetchone()
        return await public_org(conn, dict(org)) if org else None


async def brand_for_page(
    kind: Literal["survey", "reference", "assignment", "outreach", "portal"], hashed: str
) -> PublicOrg | None:
    """brand_for_org for a page reached by a link's token (0087)."""
    async with unscoped_tx() as conn:
        row = await (
            await conn.execute("select public_page_org(%s, %s) as org_id", (kind, hashed))
        ).fetchone()
    return await brand_for_org(row["org_id"]) if row and row["org_id"] else None
