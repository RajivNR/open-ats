"""Oversized bodies are refused before anything reads them (ats.api.body_limit)."""

from __future__ import annotations

from test_http import http as http

from ats.api.body_limit import body_limit


def test_a_declared_oversized_body_is_refused_on_the_public_form(http):
    client, _, data = http
    big = b"x" * (body_limit() + 1)
    response = client.post(
        f"/api/careers/{data['slug']}/jobs/{data['job']}/apply",
        content=big,
        headers={"Content-Type": "multipart/form-data; boundary=x"},
    )
    assert response.status_code == 413
    assert "more than openATS accepts" in response.json()["detail"]


def test_an_undeclared_oversized_body_is_counted_and_refused(http):
    client, _, data = http
    limit = body_limit()

    def chunks():
        # A well-formed form with a file part that never ends in time.
        yield (
            b'--x\r\nContent-Disposition: form-data; name="resume"; filename="cv.pdf"\r\n'
            b"Content-Type: application/pdf\r\n\r\n"
        )
        sent = 0
        while sent <= limit:
            yield b"x" * (1024 * 1024)
            sent += 1024 * 1024

    response = client.post(
        f"/api/careers/{data['slug']}/jobs/{data['job']}/apply",
        content=chunks(),
        headers={"Content-Type": "multipart/form-data; boundary=x"},
    )
    assert response.status_code == 413


def test_ordinary_requests_pass(http):
    client, _, _ = http
    assert client.get("/api/demo").status_code == 200
