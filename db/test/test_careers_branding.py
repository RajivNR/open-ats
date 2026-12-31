"""Careers site branding: set by an administrator, shown on the public site."""

from __future__ import annotations

from test_http import PASSWORD, add_member, login
from test_http import http as http


def test_branding_is_saved_by_an_admin_and_shown_publicly(http):
    client, _, data = http
    login(client, data)
    saved = client.put(
        "/api/settings/careers-site",
        json={
            "careers_intro": "  We build calm software.  ",
            "brand_color": "#1A7F5A",
            "logo_url": "https://cdn.example.test/logo.png",
        },
    )
    assert saved.status_code == 200, saved.text
    settings = client.get("/api/settings").json()["organization"]
    assert settings["careers_intro"] == "We build calm software."
    assert settings["brand_color"] == "#1a7f5a"

    public = client.get(f"/api/careers/{data['slug']}/jobs").json()["organization"]
    assert {key: public[key] for key in ("slug", "careers_intro", "brand_color", "logo_url")} == {
        "slug": data["slug"],
        "careers_intro": "We build calm software.",
        "brand_color": "#1a7f5a",
        "logo_url": "https://cdn.example.test/logo.png",
    }

    cleared = client.put("/api/settings/careers-site", json={"careers_intro": "   "})
    assert cleared.status_code == 200
    public = client.get(f"/api/careers/{data['slug']}/jobs").json()["organization"]
    assert public["logo_url"] is None


def test_unsafe_or_malformed_branding_is_refused(http):
    client, db, data = http
    login(client, data)
    url = "/api/settings/careers-site"
    insecure = client.put(url, json={"logo_url": "http://insecure.example.test/logo.png"})
    assert insecure.status_code == 422
    assert client.put(url, json={"logo_url": "javascript:alert(1)"}).status_code == 422
    assert client.put(url, json={"brand_color": "red"}).status_code == 422
    assert client.put(url, json={"careers_intro": "x" * 1001}).status_code == 422

    add_member(db, data["org"], "recruiter", "rita.branding@example.test")
    client.post("/api/auth/logout")
    client.post(
        "/api/auth/login", json={"email": "rita.branding@example.test", "password": PASSWORD}
    )
    assert client.put(url, json={"brand_color": "#000000"}).status_code == 403
