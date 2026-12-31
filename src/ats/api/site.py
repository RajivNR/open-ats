"""The built web app, served from the same origin as the API.

Everything outside /api is the single-page app: its assets as files, and
index.html for every route it draws. Careers pages earn server-side work.
A careers job page carries its Google for Jobs markup in the HTML itself, and
answers 404 once the role is no longer open. Google does run the app's
JavaScript, but it indexes job pages sooner from markup the server sends, and a
404 is what makes it drop a closed role rather than keep listing it. Link
previews are less patient: a chat app or social network reads the title,
description and image from the HTML and runs nothing, so careers pages carry
those in the page as sent too.

A request for an organization's own verified domain (see migration 0073) is a
visit to its careers site, so anything else there is sent to it.
"""

from __future__ import annotations

import functools
import gzip
import html
import json
import re
import uuid
from mimetypes import guess_type
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response

from ats.api.routers import careers
from ats.config import settings
from ats.core.email_config import site_address
from ats.db import unscoped_tx

router = APIRouter(include_in_schema=False)

LIST_PAGE = re.compile(r"^careers/(?P<slug>[^/]+)/?$")
TITLE = re.compile(r"<title>.*?</title>", re.S)
JOB_PAGE = re.compile(
    r"^careers/(?P<slug>[^/]+)/jobs/"
    r"(?P<job>[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})/?$"
)

# The page shell changes with every deployment, so browsers must ask again.
NO_CACHE = {"Cache-Control": "no-cache"}
# Vite names every file under assets/ by a hash of its contents, so a copy a
# browser already holds is never out of date.
IMMUTABLE = {"Cache-Control": "public, max-age=31536000, immutable"}

# Text shrinks to about a fifth when gzipped; images and fonts are compressed
# already. Below a kilobyte the saving is not worth the header.
COMPRESSIBLE = {".js", ".css", ".html", ".json", ".map", ".svg", ".txt"}
MIN_COMPRESS_BYTES = 1024
ACCEPTS_GZIP = re.compile(r"(?:^|,)\s*gzip\s*(?:;\s*q\s*=\s*(?P<q>[0-9.]+))?\s*(?:,|$)", re.I)


@functools.lru_cache(maxsize=256)
def _gzipped(file: Path, mtime_ns: int, size: int) -> bytes:
    """A built file, gzipped once per version rather than once per request."""
    return gzip.compress(file.read_bytes(), compresslevel=9, mtime=0)


def _accepts_gzip(request: Request) -> bool:
    match = ACCEPTS_GZIP.search(request.headers.get("accept-encoding", ""))
    if not match:
        return False
    try:
        return match["q"] is None or float(match["q"]) > 0
    except ValueError:
        return False


def asset_response(file: Path, path: str, request: Request) -> Response:
    """One built file, gzipped when the browser takes it and it is worth it.

    The API serves the app itself, with no proxy in front of it to compress, so
    without this every visitor downloads the app's JavaScript and CSS at full size
    before a careers page can draw.
    """
    headers = dict(IMMUTABLE) if path.startswith("assets/") else {}
    if file.suffix.lower() not in COMPRESSIBLE:
        return FileResponse(file, headers=headers)
    headers["Vary"] = "Accept-Encoding"
    stat = file.stat()
    if stat.st_size < MIN_COMPRESS_BYTES or not _accepts_gzip(request):
        return FileResponse(file, headers=headers)
    return Response(
        _gzipped(file, stat.st_mtime_ns, stat.st_size),
        media_type=guess_type(file.name)[0] or "text/plain",
        headers={**headers, "Content-Encoding": "gzip"},
    )


def script_json(data: Any) -> str:
    """JSON safe to place inside a <script> element.

    The posting description is recruiter-written text. Escaping the characters
    HTML gives meaning to keeps `</script>` or `<!--` in it from ending the
    element early, and the result still parses as the same JSON.
    """
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    for char, escaped in (
        ("<", "\\u003c"),
        (">", "\\u003e"),
        ("&", "\\u0026"),
        ("\u2028", "\\u2028"),
        ("\u2029", "\\u2029"),
    ):
        text = text.replace(char, escaped)
    return text


def job_posting_tag(markup: dict[str, Any]) -> str:
    # The id lets the app take over this element instead of adding a second one.
    return f'<script type="application/ld+json" id="job-posting">{script_json(markup)}</script>'


def plain_summary(markdown: str, limit: int = 160) -> str:
    """A posting's opening words without their formatting, for a description."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", markdown)
    text = re.sub(r"^\s*(#{1,6}|[-*]|\d+\.)\s+", "", text, flags=re.M)
    text = " ".join(text.replace("**", "").replace("*", "").split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rsplit(" ", 1)[0].rstrip(",.;:") + "\u2026"


def head_tags(title: str, description: str | None, url: str, image: str | None) -> str:
    """The page's title and the Open Graph and Twitter tags link previews read."""
    e = html.escape
    tags = [
        f"<title>{e(title)}</title>",
        f'<link rel="canonical" href="{e(url)}">',
        '<meta property="og:type" content="website">',
        f'<meta property="og:title" content="{e(title)}">',
        f'<meta property="og:url" content="{e(url)}">',
        f'<meta name="twitter:card" content="{"summary_large_image" if image else "summary"}">',
    ]
    if description:
        tags += [
            f'<meta name="description" content="{e(description)}">',
            f'<meta property="og:description" content="{e(description)}">',
        ]
    if image:
        tags.append(f'<meta property="og:image" content="{e(image)}">')
    return "".join(tags)


def _origin(request: Request, domain: str | None) -> str:
    if domain:
        return f"https://{domain}"
    base = site_address()
    return (base or str(request.base_url)).rstrip("/")


async def _custom_domain_slug(request: Request) -> str | None:
    host = (request.url.hostname or "").lower()
    base = site_address()
    if not host or host in ("localhost", "127.0.0.1", "::1"):
        return None
    if base and host == (urlparse(base).hostname or "").lower():
        return None
    return await careers.slug_for_domain(host)


def _in(directory: Path, candidate: Path) -> bool:
    return candidate.is_relative_to(directory)


ROBOTS = """User-agent: *
Allow: /careers/
Allow: /assets/
Allow: /api/careers/
Disallow: /
Sitemap: {origin}/sitemap.xml
"""


@router.get("/robots.txt", include_in_schema=False)
async def robots(request: Request) -> Response:
    """Careers pages (and what they load) may be crawled; the workspace may not."""
    on_careers_domain = await _custom_domain_slug(request) is not None
    domain = request.url.hostname if on_careers_domain else None
    return Response(ROBOTS.format(origin=_origin(request, domain)), media_type="text/plain")


@router.get("/sitemap.xml", include_in_schema=False)
async def sitemap(request: Request) -> Response:
    """Every public careers list and job. On a careers domain, only that organization's."""
    slug = await _custom_domain_slug(request)
    async with unscoped_tx() as conn:
        rows = await (await conn.execute("select * from careers_sitemap(%s)", (slug,))).fetchall()
    entries: list[str] = []
    seen: set[str] = set()
    for row in rows:
        origin = _origin(request, row["domain"])
        if row["slug"] not in seen:
            seen.add(row["slug"])
            listing = html.escape(f"{origin}/careers/{row['slug']}")
            entries.append(f"<url><loc>{listing}</loc></url>")
        loc = html.escape(f"{origin}/careers/{row['slug']}/jobs/{row['job_id']}")
        entries.append(
            f"<url><loc>{loc}</loc><lastmod>{row['updated_at'].date().isoformat()}</lastmod></url>"
        )
    body = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        + "".join(entries)
        + "</urlset>\n"
    )
    return Response(body, media_type="application/xml", headers=NO_CACHE)


@router.get("/{path:path}")
async def web_app(path: str, request: Request) -> Response:
    if path == "api" or path.startswith("api/"):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")

    dist = Path(settings().web_dist).resolve()
    index = dist / "index.html"
    if not index.is_file():
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "The web app has not been built. Run `npm run build` in web/, or set WEB_DIST.",
        )

    if path:
        file = (dist / path).resolve()
        if _in(dist, file) and file.is_file():
            return asset_response(file, path, request)

    domain_slug = await _custom_domain_slug(request)
    if domain_slug and not re.match(rf"^careers/{re.escape(domain_slug)}(/|$)", path):
        return RedirectResponse(f"/careers/{domain_slug}", status.HTTP_302_FOUND)

    page = index.read_text(encoding="utf-8")
    match = JOB_PAGE.match(path) or LIST_PAGE.match(path)
    if not match:
        return HTMLResponse(page, headers=NO_CACHE)
    head = await careers.page_head(match["slug"])
    origin = _origin(request, head.domain if head else None)
    url = f"{origin}/{path.rstrip('/')}"
    image = f"{origin}{head.image_path}" if head and head.image_path else None

    if "job" in match.groupdict():
        try:
            detail = await careers.job_detail(match["slug"], uuid.UUID(match["job"]))
        except HTTPException as exc:
            # The app still draws its own "no longer open" message.
            return HTMLResponse(page, status_code=exc.status_code, headers=NO_CACHE)
        tags = head_tags(
            f"{detail.title} at {detail.organization.name}",
            plain_summary(detail.body_md) or (head.description if head else None),
            url,
            image,
        )
        if detail.structured_data:
            tags += job_posting_tag(detail.structured_data)
    elif head:
        tags = head_tags(head.title, head.description, url, image)
    else:
        return HTMLResponse(page, headers=NO_CACHE)
    page = TITLE.sub("", page, count=1).replace("</head>", tags + "</head>", 1)
    return HTMLResponse(page, headers=NO_CACHE)
