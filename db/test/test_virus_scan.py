"""Uploaded documents are checked by ClamAV, when it is switched on, before they are stored."""

from __future__ import annotations

import asyncio
import socketserver
import struct
import threading

import pytest
from test_candidate_portal import ask_for_document, candidate_of, enter_portal
from test_http import apply, login
from test_http import http as http
from test_offer_letters import applicant
from test_referrals import member, refer, sign_in

from ats.config import settings
from ats.core import virus_scan

# Stands in for a real signature. The scanner below matches this, so no real
# test virus is kept in the repository for a desktop scanner to quarantine.
MARKER = b"ATS-TEST-MALWARE-MARKER"


class FakeClamd(socketserver.ThreadingTCPServer):
    """Answers clamd's INSTREAM command the way clamd does."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, reply: bytes | None = None) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.reply = reply
        self.received: list[bytes] = []


class Handler(socketserver.BaseRequestHandler):
    server: FakeClamd

    def handle(self) -> None:
        sock = self.request

        def read(n: int) -> bytes:
            out = b""
            while len(out) < n:
                part = sock.recv(n - len(out))
                if not part:
                    raise ConnectionError
                out += part
            return out

        assert read(len(b"zINSTREAM\0")) == b"zINSTREAM\0"
        data = b""
        while size := struct.unpack("!L", read(4))[0]:
            data += read(size)
        self.server.received.append(data)
        if self.server.reply is not None:
            reply = self.server.reply
        elif MARKER in data:
            reply = b"stream: Test.Marker FOUND"
        else:
            reply = b"stream: OK"
        sock.sendall(reply + b"\0")


@pytest.fixture
def clamd(monkeypatch):
    server = FakeClamd()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("VIRUS_SCAN", "clamav")
    monkeypatch.setenv("CLAMAV_HOST", "127.0.0.1")
    monkeypatch.setenv("CLAMAV_PORT", str(server.server_address[1]))
    settings.cache_clear()
    yield server
    server.shutdown()
    server.server_close()
    settings.cache_clear()


def documents(db, org):
    return db.execute("select count(*) n from document where org_id=%s", (org,)).fetchone()["n"]


def test_off_by_default_nothing_is_asked(monkeypatch):
    monkeypatch.delenv("VIRUS_SCAN", raising=False)
    monkeypatch.setenv("CLAMAV_PORT", "1")
    settings.cache_clear()
    try:
        asyncio.run(virus_scan.scan(MARKER))
    finally:
        settings.cache_clear()


def test_large_files_reach_the_scanner_whole(clamd):
    data = bytes(range(256)) * 1000 + b"tail"
    asyncio.run(virus_scan.scan(data))
    assert clamd.received == [data]


def test_a_scanner_error_is_not_taken_as_clean(clamd):
    clamd.reply = b"INSTREAM size limit exceeded. ERROR"
    with pytest.raises(virus_scan.ScanUnavailable):
        asyncio.run(virus_scan.scan(b"anything"))


def test_a_clean_cv_is_stored_and_a_flagged_one_is_not(http, clamd):
    client, db, data = http
    before = documents(db, data["org"])
    flagged = client.post(
        f"/api/careers/{data['slug']}/draft",
        files={"file": ("cv.txt", b"Ada Lovelace\n" + MARKER + b"\n", "text/plain")},
    )
    assert flagged.status_code == 422
    assert "virus check" in flagged.json()["detail"]
    assert documents(db, data["org"]) == before

    clean = client.post(
        f"/api/careers/{data['slug']}/draft",
        files={"file": ("cv.txt", b"Ada Lovelace\nada@example.test\n", "text/plain")},
    )
    assert clean.status_code == 201, clean.text
    assert documents(db, data["org"]) == before + 1
    assert clamd.received[-1] == b"Ada Lovelace\nada@example.test\n"


def test_the_team_referrers_and_candidates_are_all_checked(http, clamd):
    client, db, data = http
    upload = {"file": ("cv.txt", b"Grace Hopper\n" + MARKER + b"\n", "text/plain")}

    apply(client, data)
    candidate = db.execute(
        "select candidate_id from application where job_id=%s", (data["job"],)
    ).fetchone()["candidate_id"]
    login(client, data)
    assert client.post(f"/api/candidates/{candidate}/resume", files=upload).status_code == 422

    sign_in(client, member(db, data, "interviewer", "Ren"))
    referral = refer(client, data).json()["referral_id"]
    assert client.post(f"/api/referrals/{referral}/resume", files=upload).status_code == 422

    login(client, data)
    portal_candidate = candidate_of(db, applicant(client, data, "lin@example.test"))
    assert ask_for_document(client, portal_candidate).status_code == 201
    overview, _ = enter_portal(client, db, data, "lin@example.test")
    [asked] = overview["document_requests"]
    sent = client.post(
        "/api/portal/documents", files=upload, data={"request_id": asked["request_id"]}
    )
    assert sent.status_code == 422

    assert len(clamd.received) == 3
    assert documents(db, data["org"]) == 0


def test_when_the_scanner_is_down_uploads_wait(http, clamd, monkeypatch):
    client, db, data = http
    clamd.shutdown()
    clamd.server_close()
    response = client.post(
        f"/api/careers/{data['slug']}/draft",
        files={"file": ("cv.txt", b"Ada Lovelace\n", "text/plain")},
    )
    assert response.status_code == 503
    assert "try again" in response.json()["detail"]
    assert documents(db, data["org"]) == 0
