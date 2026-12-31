"""Careers site design: images, sections, look, links and a domain of its own."""

from __future__ import annotations

import io
import uuid

from PIL import Image
from test_google_for_jobs import INDEX
from test_google_for_jobs import site as site
from test_http import PASSWORD, add_member, login
from test_http import http as http

from ats.api.routers import sso_settings

URL = "/api/settings/careers-site"


def png(width=40, height=20, color=(200, 30, 30)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (width, height), color).save(out, "PNG")
    return out.getvalue()


def upload(client, data: bytes, name="image.png", content_type="image/png"):
    return client.post(f"{URL}/images", files={"file": (name, data, content_type)})


def image(client, **kwargs) -> str:
    response = upload(client, png(**kwargs))
    assert response.status_code == 201, response.text
    return response.json()["id"]


def design(**over):
    body = {
        "careers_intro": "We build calm software.",
        "brand_color": "#1A7F5A",
        "headline": "Build the tools hiring teams trust",
        "font": "serif",
        "theme": "dark",
        "button_shape": "pill",
        "job_layout": "grid",
        "accent_color": "#F5B400",
        "website_url": "https://acme.example.test",
        "social_links": {"linkedin": "https://linkedin.example.test/acme"},
        "footer_text": "Acme is an equal opportunity employer.",
        "sections": [],
    }
    return body | over


def test_an_admin_designs_the_whole_site_and_candidates_see_it(http):
    client, _, data = http
    login(client, data)
    logo, hero, photo = image(client), image(client, width=1200, height=400), image(client)
    sections = [
        {"kind": "about", "title": "Who we are", "body_md": "A small **team**."},
        {"kind": "jobs", "title": "Open roles"},
        {
            "kind": "benefits",
            "title": "Benefits",
            "items": [{"heading": "Four-day week", "body": "Fridays are yours."}],
        },
        {
            "kind": "team",
            "title": "Meet the team",
            "items": [{"heading": "Ada", "subheading": "Engineer", "image_id": photo}],
        },
        {
            "kind": "testimonials",
            "title": "In their words",
            "is_visible": False,
            "items": [{"heading": "Grace", "body": "Best job I have had."}],
        },
        {
            "kind": "faq",
            "title": "Questions",
            "items": [{"heading": "Remote?", "body": "Anywhere in Europe."}],
        },
    ]
    saved = client.put(
        URL,
        json=design(
            logo_url="https://cdn.example.test/logo.png",
            logo_image_id=logo,
            hero_image_id=hero,
            sections=sections,
        ),
    )
    assert saved.status_code == 200, saved.text
    view = client.get(URL).json()
    assert view["headline"] == "Build the tools hiring teams trust"
    assert view["brand_color"] == "#1a7f5a" and view["accent_color"] == "#f5b400"
    assert [s["kind"] for s in view["sections"]] == [
        "about", "jobs", "benefits", "team", "testimonials", "faq"
    ]
    assert view["sections"][3]["items"][0]["image_id"] == photo
    assert view["sections"][4]["is_visible"] is False

    client.cookies.clear()
    org = client.get(f"/api/careers/{data['slug']}/jobs").json()["organization"]
    # The uploaded logo wins over the link.
    assert org["logo_url"] == f"/api/careers/images/{logo}"
    site = org["site"]
    assert site["hero_image_url"] == f"/api/careers/images/{hero}"
    assert (site["font"], site["theme"], site["button_shape"], site["job_layout"]) == (
        "serif", "dark", "pill", "grid"
    )
    assert site["social_links"] == [
        {"kind": "linkedin", "url": "https://linkedin.example.test/acme"}
    ]
    # Hidden sections stay out of the public page; the rest keep their order.
    assert [s["title"] for s in site["sections"]] == [
        "Who we are", "Open roles", "Benefits", "Meet the team", "Questions"
    ]
    assert site["sections"][3]["items"] == [
        {
            "heading": "Ada",
            "subheading": "Engineer",
            "body": None,
            "image_url": f"/api/careers/images/{photo}",
        }
    ]
    detail = client.get(f"/api/careers/{data['slug']}/jobs/{data['job']}").json()
    assert detail["organization"]["site"]["theme"] == "dark"

    served = client.get(f"/api/careers/images/{hero}")
    assert served.status_code == 200
    assert served.headers["content-type"] == "image/png"
    assert "immutable" in served.headers["cache-control"]
    assert served.headers["x-content-type-options"] == "nosniff"
    assert Image.open(io.BytesIO(served.content)).size == (1200, 400)
    assert client.get(f"/api/careers/images/{uuid.uuid4()}").status_code == 404


def test_photos_lose_their_metadata_and_stand_upright(http):
    client, _, data = http
    login(client, data)
    exif = Image.Exif()
    exif[0x010F] = "PhoneMaker"  # Make
    exif[0x0112] = 6  # Orientation: rotate 90° clockwise to display
    out = io.BytesIO()
    Image.new("RGB", (60, 30), (10, 120, 200)).save(out, "JPEG", exif=exif.tobytes())

    uploaded = upload(client, out.getvalue(), "photo.jpg", "image/jpeg")
    assert uploaded.status_code == 201, uploaded.text
    assert (uploaded.json()["width"], uploaded.json()["height"]) == (30, 60)

    served = client.get(uploaded.json()["url"])
    stored = Image.open(io.BytesIO(served.content))
    assert served.headers["content-type"] == "image/jpeg"
    assert stored.size == (30, 60)
    assert dict(stored.getexif()) == {}

    huge = upload(client, png(width=4000, height=1000))
    assert (huge.json()["width"], huge.json()["height"]) == (2400, 600)


def test_uploads_that_are_not_images_are_refused(http):
    client, db, data = http
    login(client, data)
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    assert upload(client, svg, "logo.svg", "image/svg+xml").status_code == 415
    assert upload(client, b"%PDF-1.4 not an image", "logo.png").status_code == 415
    assert upload(client, b"").status_code == 422
    assert upload(client, b"x" * (5 * 1024 * 1024 + 1)).status_code == 413

    add_member(db, data["org"], "recruiter", "rita.design@example.test")
    client.post("/api/auth/logout")
    client.post("/api/auth/login", json={"email": "rita.design@example.test", "password": PASSWORD})
    assert upload(client, png()).status_code == 403
    assert client.get(URL).status_code == 403
    assert client.put(URL, json=design()).status_code == 403


def test_incomplete_or_unsafe_designs_are_refused(http):
    client, db, data = http
    login(client, data)

    def refused(**over):
        response = client.put(URL, json=design(**over))
        assert response.status_code == 422, response.text
        return response.json()["detail"][0]["msg"] if isinstance(
            response.json()["detail"], list
        ) else response.json()["detail"]

    assert "Write something" in refused(sections=[{"kind": "about", "title": "About"}])
    assert "at least one entry" in refused(sections=[{"kind": "benefits", "title": "Perks"}])
    assert "a question and an answer" in refused(
        sections=[{"kind": "faq", "title": "FAQ", "items": [{"heading": "Remote?"}]}]
    )
    assert "a quote" in refused(
        sections=[{"kind": "testimonials", "title": "Q", "items": [{"heading": "Grace"}]}]
    )
    assert "only appear once" in refused(
        sections=[{"kind": "jobs", "title": "Roles"}, {"kind": "jobs", "title": "More roles"}]
    )
    refused(social_links={"linkedin": "http://linkedin.example.test/acme"})
    refused(social_links={"myspace": "https://myspace.example.test/acme"})
    refused(website_url="javascript:alert(1)")
    refused(font="Comic Sans")
    refused(accent_color="yellow")
    refused(meta_description="x" * 201)
    refused(custom_domain="not a domain")
    assert "no longer available" in refused(hero_image_id=str(uuid.uuid4()))

    # Another organization's image is not this one's to show.
    other = db.execute(
        "insert into organization(name,slug) values('Other',%s) returning id",
        ("other-" + uuid.uuid4().hex[:10],),
    ).fetchone()["id"]
    theirs = db.execute(
        "insert into careers_asset(org_id,storage_key,content_type,byte_size,width,height,"
        "checksum_sha256) values(%s,'k','image/png',1,1,1,%s) returning id",
        (other, "0" * 64),
    ).fetchone()["id"]
    assert "no longer available" in refused(logo_image_id=str(theirs))
    assert client.get(URL).json()["headline"] is None


def test_unused_images_are_forgotten_after_a_day(http):
    client, db, data = http
    login(client, data)
    kept, dropped, fresh = image(client), image(client, color=(1, 2, 3)), image(client, width=9)
    db.execute(
        "update careers_asset set created_at = now() - interval '2 days' where id = any(%s)",
        ([kept, dropped],),
    )
    assert client.put(URL, json=design(hero_image_id=kept)).status_code == 200
    remaining = {
        str(row["id"])
        for row in db.execute(
            "select id from careers_asset where org_id=%s", (data["org"],)
        ).fetchall()
    }
    # The fresh one may belong to an edit that is still open somewhere.
    assert remaining == {kept, fresh}
    assert client.get(f"/api/careers/images/{dropped}").status_code == 404
    assert client.get(f"/api/careers/images/{kept}").status_code == 200


def test_a_custom_domain_serves_the_site_only_once_dns_proves_it(site, monkeypatch):
    client, db, data = site
    login(client, data)
    records: list[str] = []

    async def lookup(name: str) -> list[str]:
        return records if name == "_ats-verification.jobs.acme.test" else []

    monkeypatch.setattr(sso_settings, "lookup_txt", lookup)

    own = client.put(URL, json=design(custom_domain="ats.example.test"))
    assert own.status_code == 422 and "own address" in own.json()["detail"]

    saved = client.put(URL, json=design(custom_domain="HTTPS://Jobs.Acme.test./careers"))
    assert saved.status_code == 200, saved.text
    domain = saved.json()["domain"]
    assert saved.json()["custom_domain"] == "jobs.acme.test"
    assert domain["record_name"] == "_ats-verification.jobs.acme.test"
    assert domain["record_value"].startswith("ats-verification=")
    assert domain["points_to"] == "ats.example.test"
    assert domain["verified_at"] is None

    # Unproven, the domain is just another host name.
    assert client.get("https://jobs.acme.test/", follow_redirects=False).text == INDEX
    missing = client.post(f"{URL}/domain/verify")
    assert missing.status_code == 422 and "No TXT record" in missing.json()["detail"]

    records.append(domain["record_value"])
    verified = client.post(f"{URL}/domain/verify")
    assert verified.status_code == 200 and verified.json()["domain"]["verified_at"]

    client.cookies.clear()
    home = client.get("https://jobs.acme.test/", follow_redirects=False)
    assert home.status_code == 302 and home.headers["location"] == f"/careers/{data['slug']}"
    other = client.get("https://jobs.acme.test/jobs/1/board", follow_redirects=False)
    assert other.headers["location"] == f"/careers/{data['slug']}"
    page = client.get(f"https://jobs.acme.test/careers/{data['slug']}")
    assert page.status_code == 200
    assert f'<link rel="canonical" href="https://jobs.acme.test/careers/{data["slug"]}">' in (
        page.text
    )
    # The workspace's own address is unaffected.
    assert client.get("/", follow_redirects=False).text == INDEX

    login(client, data)
    # Saving again keeps the proof; a different domain starts over.
    again = client.put(URL, json=design(custom_domain="jobs.acme.test", headline="Hi"))
    assert again.json()["domain"]["verified_at"]
    moved = client.put(URL, json=design(custom_domain="careers.acme.test"))
    assert moved.json()["domain"]["verified_at"] is None
    assert moved.json()["domain"]["record_value"] != domain["record_value"]
    assert client.get("https://jobs.acme.test/", follow_redirects=False).status_code == 200

    # Somebody else proving it first leaves nothing for a second claim.
    other_org = db.execute(
        "insert into organization(name,slug) values('Other',%s) returning id",
        ("other-" + uuid.uuid4().hex[:10],),
    ).fetchone()["id"]
    db.execute(
        "insert into careers_site(org_id,custom_domain,domain_token,domain_verified_at)"
        " values(%s,'careers.acme.test','abcdefghijklmnopqrstuv',now())",
        (other_org,),
    )
    records[:] = [moved.json()["domain"]["record_value"]]

    async def lookup_any(name: str) -> list[str]:
        return records

    monkeypatch.setattr(sso_settings, "lookup_txt", lookup_any)
    taken = client.post(f"{URL}/domain/verify")
    assert taken.status_code == 409


def test_careers_pages_describe_themselves_to_link_previews(site):
    client, _, data = site
    login(client, data)
    share = image(client, width=1200, height=630)
    client.put(
        URL,
        json=design(
            meta_title='Jobs at Test "<script>',
            meta_description="Calm software, calm hiring.",
            share_image_id=share,
        ),
    )
    client.cookies.clear()

    page = client.get(f"/careers/{data['slug']}").text
    assert "<title>Jobs at Test &quot;&lt;script&gt;</title>" in page
    assert "<title>openATS</title>" not in page
    assert '<meta name="description" content="Calm software, calm hiring.">' in page
    assert (
        f'<meta property="og:image" content="https://ats.example.test/api/careers/images/{share}">'
        in page
    )
    assert '<meta name="twitter:card" content="summary_large_image">' in page

    job = client.get(f"/careers/{data['slug']}/jobs/{data['job']}").text
    assert "<title>Engineer at Test</title>" in job
    assert '<meta property="og:description" content="Build things">' in job

    # A slug with no careers site gets the plain app, which says so itself.
    assert client.get("/careers/no-such-org").text == INDEX


def test_audit_log_records_design_changes_without_their_content(http):
    client, db, data = http
    login(client, data)
    client.put(URL, json=design(footer_text="Private until launch"))
    rows = db.execute(
        "select after from audit_log where org_id=%s and entity_type='careers_site'",
        (data["org"],),
    ).fetchall()
    assert rows and "footer_text" in rows[-1]["after"]["fields"]
    assert "Private until launch" not in str(rows)


def test_no_cname_is_suggested_for_a_server_reached_by_ip_address(http, monkeypatch):
    from ats.config import settings

    client, _, data = http
    monkeypatch.setenv("PUBLIC_BASE_URL", "")
    settings.cache_clear()
    login(client, data)
    saved = client.put(URL, json=design(custom_domain="jobs.acme.test"))
    assert saved.json()["domain"]["points_to"] == "testserver"
    local = client.get(URL, headers={"host": "127.0.0.1:8000"})
    assert local.status_code == 200, local.text
    assert local.json()["domain"]["points_to"] is None
