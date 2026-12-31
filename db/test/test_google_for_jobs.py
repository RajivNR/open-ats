"""Google for Jobs: markup in the served HTML, and Indexing API notifications."""

from __future__ import annotations

import functools
import json
import re
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from joserfc import jwt
from joserfc.jwk import RSAKey
from test_http import http as http
from test_http import login

from ats.config import settings
from ats.core import search_indexing
from ats.core.search_indexing import IndexingError, notify_google

INDEX = "<!doctype html><html><head><title>openATS</title></head><body><div id=root></div></body>"


def publish_job(client, reference, body="Build things.", locations=None):
    job = client.post(
        "/api/jobs",
        json={
            "reference": reference,
            "title": "Engineer",
            "locations": [{"city": "London", "country_code": "GB"}]
            if locations is None
            else locations,
        },
    )
    assert job.status_code == 201, job.text
    job_id = job.json()["job_id"]
    assert client.patch(f"/api/jobs/{job_id}", json={"status": "open"}).status_code == 200
    published = client.post(f"/api/jobs/{job_id}/publish", json={"body_md": body})
    assert published.status_code == 200, published.text
    return job_id


def queued(db, job_id):
    return db.execute(
        "select kind, status, url_path, attempts, last_status_code, last_error"
        " from search_notification where job_id=%s order by created_at",
        (job_id,),
    ).fetchall()


def pending(db, job_id):
    return [row for row in queued(db, job_id) if row["status"] == "pending"]


def settle(db, job_id):
    """Pretend the worker already sent what was waiting."""
    db.execute(
        "update search_notification set status='sent' where job_id=%s and status='pending'",
        (job_id,),
    )


# ---------------------------------------------------------------------------
# The served page
# ---------------------------------------------------------------------------


@pytest.fixture
def site(http, tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(INDEX, encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log('app')", encoding="utf-8")
    monkeypatch.setenv("WEB_DIST", str(dist))
    settings.cache_clear()
    yield http


def embedded_markup(page):
    match = re.search(
        r'<script type="application/ld\+json" id="job-posting">(.*?)</script></head>', page, re.S
    )
    return json.loads(match.group(1)) if match else None


def test_job_page_html_carries_the_posting_markup(site):
    client, _, data = site
    login(client, data)
    job = publish_job(client, "WEB-1", body="Apply </script><script>alert(1)</script> now.")
    client.cookies.clear()

    page = client.get(f"/careers/{data['slug']}/jobs/{job}")
    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    assert page.headers["cache-control"] == "no-cache"
    # Exactly one script element: the description cannot end it early.
    assert page.text.count("</script>") == 1
    markup = embedded_markup(page.text)
    api = client.get(f"/api/careers/{data['slug']}/jobs/{job}").json()["structured_data"]
    assert markup == api
    assert "&lt;/script&gt;" in markup["description"]


def test_closed_job_page_is_a_404_so_google_drops_it(site):
    client, _, data = site
    login(client, data)
    job = publish_job(client, "WEB-2")
    client.patch(f"/api/jobs/{job}", json={"status": "closed"})
    page = client.get(f"/careers/{data['slug']}/jobs/{job}")
    assert page.status_code == 404
    # The app is still there to say the role has closed.
    assert page.text == INDEX


def test_other_paths_get_the_app_assets_or_api_404s(site):
    client, _, data = site
    # The fixture's job has no country, so its page has no markup to send.
    plain = client.get(f"/careers/{data['slug']}/jobs/{data['job']}")
    assert plain.status_code == 200 and "job-posting" not in plain.text
    assert "<title>Engineer at Test</title>" in plain.text
    assert client.get("/jobs/123/board").text == INDEX
    assert client.get("/").text == INDEX
    asset = client.get("/assets/app.js")
    assert asset.status_code == 200 and asset.text == "console.log('app')"
    assert client.get("/assets/..%2F..%2Fpyproject.toml").text == INDEX
    missing = client.get("/api/no-such-endpoint")
    assert missing.status_code == 404 and missing.json() == {"detail": "Not Found"}
    assert client.get("/health").json()["status"] == "ok"


def test_built_assets_are_gzipped_and_cached_for_good(site):
    client, _, _ = site
    dist = settings().web_dist
    css = ".careers-hero { display:block; }\n" * 200
    (Path(dist) / "assets" / "app.css").write_bytes(css.encode())
    (Path(dist) / "assets" / "logo.png").write_bytes(b"\x89PNG" + b"\0" * 4096)

    sent = client.get("/assets/app.css", headers={"Accept-Encoding": "gzip, br"})
    assert sent.status_code == 200 and sent.text == css
    assert sent.headers["content-encoding"] == "gzip"
    assert int(sent.headers["content-length"]) < len(css) // 10
    assert sent.headers["content-type"].startswith("text/css")
    assert sent.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert sent.headers["vary"] == "Accept-Encoding"

    # A browser that does not take gzip, or refuses it, gets the file as it is.
    for refusal in ("identity", "gzip;q=0, deflate"):
        plain = client.get("/assets/app.css", headers={"Accept-Encoding": refusal})
        assert "content-encoding" not in plain.headers and plain.text == css
    # Too small to be worth it, and already compressed.
    for name in ("app.js", "logo.png"):
        kept = client.get(f"/assets/{name}", headers={"Accept-Encoding": "gzip"})
        assert "content-encoding" not in kept.headers
        assert kept.headers["cache-control"] == "public, max-age=31536000, immutable"
    # The page shell is still asked for again on every visit.
    assert client.get("/").headers["cache-control"] == "no-cache"


def test_without_a_build_the_app_paths_say_so(http, tmp_path, monkeypatch):
    client, _, _ = http
    monkeypatch.setenv("WEB_DIST", str(tmp_path / "nothing"))
    settings.cache_clear()
    response = client.get("/careers")
    assert response.status_code == 404
    assert "npm run build" in response.json()["detail"]


# ---------------------------------------------------------------------------
# What gets queued
# ---------------------------------------------------------------------------


def test_publishing_editing_and_closing_queue_one_notification_each_time(http):
    client, db, data = http
    login(client, data)
    job = publish_job(client, "IDX-1")
    [row] = pending(db, job)
    assert row["kind"] == "URL_UPDATED"
    assert row["url_path"] == f"/careers/{data['slug']}/jobs/{job}"

    # Several edits before the worker runs are one request about the latest state.
    client.patch(f"/api/jobs/{job}", json={"title": "Senior Engineer"})
    client.patch(f"/api/jobs/{job}", json={"locations": [{"country_code": "FR"}]})
    assert [r["kind"] for r in pending(db, job)] == ["URL_UPDATED"]
    settle(db, job)

    # Saving without changing anything Google shows sends nothing.
    client.patch(f"/api/jobs/{job}", json={"title": "Senior Engineer", "openings": 3})
    client.patch(f"/api/jobs/{job}", json={"locations": [{"country_code": "FR"}]})
    assert pending(db, job) == []

    client.patch(f"/api/jobs/{job}", json={"status": "closed"})
    assert [r["kind"] for r in pending(db, job)] == ["URL_DELETED"]


def test_unpublishing_confidentiality_and_drafts(http):
    client, db, data = http
    login(client, data)
    job = publish_job(client, "IDX-2")
    settle(db, job)
    client.post(f"/api/jobs/{job}/unpublish")
    assert [r["kind"] for r in pending(db, job)] == ["URL_DELETED"]
    settle(db, job)

    client.post(f"/api/jobs/{job}/publish", json={"body_md": "Back again."})
    assert [r["kind"] for r in pending(db, job)] == ["URL_UPDATED"]
    settle(db, job)
    client.patch(f"/api/jobs/{job}", json={"is_confidential": True})
    assert [r["kind"] for r in pending(db, job)] == ["URL_DELETED"]

    # A job that never went live has nothing to tell Google.
    draft = client.post("/api/jobs", json={"reference": "IDX-3", "title": "Engineer"}).json()
    client.patch(f"/api/jobs/{draft['job_id']}", json={"title": "Engineer II", "status": "open"})
    assert queued(db, draft["job_id"]) == []


# ---------------------------------------------------------------------------
# The worker
# ---------------------------------------------------------------------------


@pytest.fixture
def google(tmp_path, monkeypatch):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    credentials = tmp_path / "service-account.json"
    credentials.write_text(
        json.dumps(
            {
                "type": "service_account",
                "client_email": "indexer@example-project.iam.gserviceaccount.com",
                "private_key_id": "key-1",
                "private_key": pem,
                "token_uri": "https://oauth2.googleapis.com/token",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("GOOGLE_INDEXING_CREDENTIALS_FILE", str(credentials))
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://jobs.example.test/")
    settings.cache_clear()
    search_indexing.forget_token()

    class Google:
        publish_status = 200
        token_status = 200
        tokens: list[dict[str, list[str]]] = []
        published: list[tuple[str, dict[str, str]]] = []
        public_key = key.public_key()

        def handler(self, request: httpx.Request) -> httpx.Response:
            if request.url == "https://oauth2.googleapis.com/token":
                self.tokens.append(parse_qs(request.content.decode()))
                if self.token_status != 200:
                    return httpx.Response(self.token_status, text="invalid_grant")
                return httpx.Response(200, json={"access_token": "ya29.test", "expires_in": 3599})
            assert request.url == search_indexing.PUBLISH_URL
            self.published.append(
                (request.headers["authorization"], json.loads(request.content))
            )
            return httpx.Response(self.publish_status, json={})

        def run(self, client):
            transport = httpx.MockTransport(self.handler)
            return client.portal.call(functools.partial(notify_google, transport=transport))

    fake = Google()
    fake.tokens, fake.published = [], []
    yield fake
    search_indexing.forget_token()
    settings.cache_clear()


def test_without_credentials_waiting_notifications_are_skipped(http):
    client, db, data = http
    login(client, data)
    job = publish_job(client, "IDX-4")
    assert client.portal.call(notify_google) == 0
    assert [r["status"] for r in queued(db, job)] == ["skipped"]


def test_worker_signs_in_as_the_service_account_and_notifies_google(http, google):
    client, db, data = http
    login(client, data)
    job = publish_job(client, "IDX-5")

    assert google.run(client) >= 1
    [grant] = google.tokens
    assert grant["grant_type"] == ["urn:ietf:params:oauth:grant-type:jwt-bearer"]
    token = jwt.decode(grant["assertion"][0], RSAKey.import_key(google.public_key))
    assert token.header["kid"] == "key-1"
    assert token.claims["iss"] == "indexer@example-project.iam.gserviceaccount.com"
    assert token.claims["scope"] == "https://www.googleapis.com/auth/indexing"
    assert token.claims["aud"] == "https://oauth2.googleapis.com/token"

    url = f"https://jobs.example.test/careers/{data['slug']}/jobs/{job}"
    assert ("Bearer ya29.test", {"url": url, "type": "URL_UPDATED"}) in google.published
    [row] = queued(db, job)
    assert row["status"] == "sent" and row["last_status_code"] == 200

    # The token is reused rather than fetched for every pass.
    client.patch(f"/api/jobs/{job}", json={"status": "closed"})
    google.run(client)
    assert len(google.tokens) == 1
    assert ("Bearer ya29.test", {"url": url, "type": "URL_DELETED"}) in google.published


def test_refusals_are_retried_with_a_reason(http, google):
    client, db, data = http
    login(client, data)
    job = publish_job(client, "IDX-6")
    google.publish_status = 403
    google.run(client)
    [row] = queued(db, job)
    assert row["status"] == "pending" and row["attempts"] == 1
    assert row["last_status_code"] == 403 and "Search Console" in row["last_error"]

    other = publish_job(client, "IDX-7")
    db.execute("update search_notification set next_attempt_at=now() where status='pending'")
    search_indexing.forget_token()
    google.token_status = 400
    google.run(client)
    [row] = queued(db, other)
    assert row["status"] == "pending" and "refused the service account" in row["last_error"]


def test_an_unreadable_key_leaves_the_queue_untouched(http, google, tmp_path, monkeypatch):
    client, db, data = http
    login(client, data)
    job = publish_job(client, "IDX-8")
    broken = tmp_path / "broken.json"
    broken.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("GOOGLE_INDEXING_CREDENTIALS_FILE", str(broken))
    settings.cache_clear()
    with pytest.raises(IndexingError):
        google.run(client)
    [row] = queued(db, job)
    assert row["status"] == "pending" and row["attempts"] == 0


def test_robots_and_the_sitemap_list_only_public_careers_pages(site):
    client, db, data = site
    login(client, data)
    job = publish_job(client, "WEB-SITEMAP")
    hidden = publish_job(client, "WEB-HIDDEN")
    db.execute("update job set is_confidential = true where id = %s", (hidden,))

    robots = client.get("/robots.txt")
    assert robots.status_code == 200 and robots.headers["content-type"].startswith("text/plain")
    assert "Allow: /careers/" in robots.text and "Disallow: /\n" in robots.text
    assert "Sitemap: https://ats.example.test/sitemap.xml" in robots.text

    sitemap = client.get("/sitemap.xml")
    assert sitemap.status_code == 200
    assert sitemap.headers["content-type"].startswith("application/xml")
    assert f"/careers/{data['slug']}/jobs/{job}</loc>" in sitemap.text
    assert f"/careers/{data['slug']}</loc>" in sitemap.text
    assert str(hidden) not in sitemap.text
