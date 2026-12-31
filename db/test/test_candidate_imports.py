"""Imports from Greenhouse, Lever, Ashby and Workable, against fakes shaped like their APIs."""

from __future__ import annotations

import base64
import json

import httpx
import pytest
from test_documents import pdf
from test_http import PASSWORD, add_member, apply, login
from test_http import http as http

from ats.config import settings
from ats.core import ats_imports
from ats.core.candidate_imports import run_candidate_imports

KEY = "secret-key-123"
CV_URL = "https://files.example.test/resumes/ada.pdf"


def basic(request: httpx.Request) -> str:
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    return base64.b64decode(value).decode().split(":")[0] if scheme == "Basic" else ""


class Sources:
    """The four services, as far as an import reads them."""

    def __init__(self) -> None:
        self.cv = pdf()
        self.calls: list[str] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.calls.append(f"{request.method} {url}")
        if url == CV_URL:
            return httpx.Response(200, content=self.cv)
        if url.startswith(ats_imports.GREENHOUSE):
            if basic(request) != KEY:
                return httpx.Response(401)
            page = int(request.url.params["page"])
            people = {
                1: [
                    {
                        "id": 101,
                        "first_name": "Grace",
                        "last_name": "Hopper",
                        "company": "Remington Rand",
                        "title": "Engineer",
                        "email_addresses": [{"value": "grace@example.test", "type": "personal"}],
                        "phone_numbers": [{"value": "+1 202 555 0147"}],
                        "social_media_addresses": [{"value": "https://linkedin.com/in/grace"}],
                        "tags": ["COBOL", "Navy"],
                        "attachments": [{"filename": "grace.pdf", "url": CV_URL, "type": "resume"}],
                    },
                    {
                        "id": 102,
                        "first_name": "Ada",
                        "last_name": "Lovelace",
                        "email_addresses": [{"value": "ada@example.test"}],
                    },
                ],
                2: [{"id": 103, "first_name": "Nobody", "last_name": "Emailless"}],
            }[page]
            link = (
                '<https://harvest.greenhouse.io/v1/candidates?page=2>; rel="next"'
                if page == 1
                else ""
            )
            return httpx.Response(200, json=people, headers={"link": link})
        if url.startswith(ats_imports.LEVER):
            if basic(request) != KEY:
                return httpx.Response(401)
            if "/resumes/r1/download" in url:
                return httpx.Response(200, content=self.cv)
            if url.endswith("/resumes"):
                return httpx.Response(
                    200, json={"data": [{"id": "r1", "file": {"name": "lin.pdf", "ext": "pdf"}}]}
                )
            # One person, two opportunities.
            opportunity = {
                "contact": "contact-1",
                "name": "Lin Kurosawa",
                "emails": ["lin@example.test"],
                "phones": [{"value": "+81 3 1234 5678"}],
                "links": ["https://www.linkedin.com/in/lin"],
                "tags": ["Rust"],
                "headline": "Systems engineer",
            }
            if "offset" not in url:
                return httpx.Response(
                    200,
                    json={
                        "data": [{**opportunity, "id": "opp-1"}],
                        "hasNext": True,
                        "next": "tok2",
                    },
                )
            return httpx.Response(
                200, json={"data": [{**opportunity, "id": "opp-2"}], "hasNext": False}
            )
        if url.startswith(ats_imports.ASHBY):
            if basic(request) != KEY:
                return httpx.Response(401)
            body = json.loads(request.content)
            if url.endswith("/file.info"):
                assert body == {"fileHandle": "handle-1"}
                return httpx.Response(200, json={"success": True, "results": {"url": CV_URL}})
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "results": [
                        {
                            "id": "ash-1",
                            "name": "Mae Jemison",
                            "primaryEmailAddress": {"value": "mae@example.test"},
                            "position": "Astronaut",
                            "company": "NASA",
                            "tags": [{"title": "Space"}],
                            "resumeFileHandle": {"handle": "handle-1", "name": "mae.pdf"},
                        }
                    ],
                    "moreDataAvailable": False,
                },
            )
        if "workable.com" in url:
            if request.headers.get("authorization") != f"Bearer {KEY}":
                return httpx.Response(401)
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "id": "w1",
                            "firstname": "Katherine",
                            "lastname": "Johnson",
                            "email": "katherine@example.test",
                            "headline": "Mathematician",
                        }
                    ],
                    "paging": {"next": "https://elsewhere.example.test/spi/v3/candidates?since=w1"},
                },
            )
        return httpx.Response(404)


@pytest.fixture
def sources(http, monkeypatch):
    client, db, data = http
    # CV addresses are checked for public hosts by DNS; the fakes have none.
    monkeypatch.setenv("WEBHOOK_ALLOW_PRIVATE_ADDRESSES", "true")
    settings.cache_clear()
    fake = Sources()
    monkeypatch.setattr(
        ats_imports,
        "http_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(fake.handle)),
    )
    login(client, data)
    return client, db, data, fake


def start(client, source, **body):
    return client.post("/api/imports", json={"source": source, "api_key": KEY, **body})


def run_until_done(client, limit=5):
    for _ in range(limit):
        client.portal.call(run_candidate_imports)
        [latest] = client.get("/api/imports").json()[:1]
        if latest["status"] not in ("queued", "running"):
            return latest
    raise AssertionError("the import did not finish")


def test_greenhouse_imports_people_cvs_and_tags_and_leaves_duplicates_alone(sources):
    client, db, data, fake = sources
    apply(client, data)  # ada@example.test is already in openATS
    preview = client.post(
        "/api/imports/preview", json={"source": "greenhouse", "api_key": KEY}
    ).json()
    assert [(p["name"], p["status"], p["has_cv"]) for p in preview["people"]] == [
        ("Grace Hopper", "new", True),
        ("Ada Lovelace", "in_ats", False),
    ]
    assert preview["more"] is True

    assert start(client, "greenhouse").status_code == 201
    done = run_until_done(client)
    assert done["status"] == "done" and done["pages"] == 2
    assert (done["imported"], done["duplicates"], done["skipped"], done["cvs"]) == (1, 1, 1, 1)
    assert (
        db.execute(
            "select credentials_sealed from candidate_import where id=%s", (done["id"],)
        ).fetchone()["credentials_sealed"]
        is None
    )

    grace = db.execute(
        "select c.id, c.current_title, c.current_company, s.name as source from candidate c"
        " join candidate_email e on e.candidate_id = c.id"
        " join candidate_source s on s.id = c.source_id"
        " where e.email = 'grace@example.test'"
    ).fetchone()
    assert (grace["current_title"], grace["current_company"]) == ("Engineer", "Remington Rand")
    assert grace["source"] == "Imported from Greenhouse"
    tags = {
        r["name"]
        for r in db.execute(
            "select t.name::text from candidate_tag ct join tag t on t.id = ct.tag_id"
            " where ct.candidate_id = %s",
            (grace["id"],),
        ).fetchall()
    }
    assert tags == {"COBOL", "Navy"}
    [cv] = db.execute(
        "select kind::text, filename, mime_type from document where candidate_id=%s", (grace["id"],)
    ).fetchall()
    assert cv == {"kind": "resume", "filename": "grace.pdf", "mime_type": "application/pdf"}

    # Run again: nobody is added twice.
    assert start(client, "greenhouse").status_code == 201
    again = run_until_done(client)
    assert again["imported"] == 0 and again["skipped"] == 2 and again["duplicates"] == 1


def test_lever_keys_people_by_contact_so_two_opportunities_make_one_candidate(sources):
    client, db, data, fake = sources
    assert start(client, "lever").status_code == 201
    done = run_until_done(client)
    assert (done["imported"], done["skipped"], done["cvs"]) == (1, 1, 1)
    row = db.execute(
        "select c.headline, l.external_id from candidate c"
        " join candidate_import_link l on l.candidate_id = c.id where l.source = 'lever'"
    ).fetchone()
    assert row == {"headline": "Systems engineer", "external_id": "contact-1"}


def test_ashby_cvs_come_through_file_info(sources):
    client, db, data, fake = sources
    assert start(client, "ashby", include_cvs=True).status_code == 201
    done = run_until_done(client)
    assert (done["imported"], done["cvs"]) == (1, 1)
    assert any(call.endswith("/file.info") for call in fake.calls)


def test_a_refused_key_stops_with_a_reason_and_the_key_is_removed(sources):
    client, db, data, fake = sources
    refused = client.post(
        "/api/imports/preview", json={"source": "greenhouse", "api_key": "wrong-key-1"}
    )
    assert refused.status_code == 422 and "refused the API key" in refused.json()["detail"]
    assert (
        client.post(
            "/api/imports", json={"source": "greenhouse", "api_key": "wrong-key-1"}
        ).status_code
        == 201
    )
    done = run_until_done(client)
    assert done["status"] == "failed" and "refused the API key" in done["last_error"]
    assert (
        db.execute(
            "select credentials_sealed from candidate_import where id=%s", (done["id"],)
        ).fetchone()["credentials_sealed"]
        is None
    )


def test_workable_is_never_followed_to_another_host(sources):
    client, db, data, fake = sources
    bad = start(client, "workable", account="Not a name!")
    assert bad.status_code == 422 and "Workable account name" in bad.json()["detail"]
    assert start(client, "workable", account="acme").status_code == 201
    done = run_until_done(client)
    assert done["status"] == "failed" and "another host" in done["last_error"]
    assert not any("elsewhere.example.test" in call for call in fake.calls)


def test_one_import_at_a_time_and_only_for_administrators(sources):
    client, db, data, fake = sources
    first = start(client, "greenhouse")
    assert first.status_code == 201
    assert start(client, "lever").status_code == 409
    cancelled = client.post(f"/api/imports/{first.json()['id']}/cancel").json()
    assert cancelled["status"] == "cancelled"
    assert start(client, "lever").status_code == 201

    add_member(db, data["org"], "recruiter", "rec@imports.test")
    client.post("/api/auth/login", json={"email": "rec@imports.test", "password": PASSWORD})
    assert client.get("/api/imports").status_code == 403
    assert start(client, "greenhouse").status_code == 403
