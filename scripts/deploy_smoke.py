"""Check a running installation from the outside, as a browser reaches it.

    ATS_OWNER_PASSWORD=... python scripts/deploy_smoke.py https://ats.example setup --email EMAIL
    ATS_OWNER_PASSWORD=... python scripts/deploy_smoke.py https://ats.example later --email EMAIL
    ATS_OWNER_PASSWORD=... python scripts/deploy_smoke.py https://ats.example restored --email EMAIL

`setup` signs in, adds a candidate, uploads a CV and reads it back, and checks
that the EICAR test file is refused by the virus check. `later` adds a second
candidate after a backup was taken. `restored`, after deploy/restore.sh, checks
that the first candidate and their CV came back and the second is gone. What
the steps share is kept in a state file beside this script's working directory.

Uses only the standard library, so it runs on any machine with Python 3.12.
Certificates are verified. --insecure permits a self-signed loopback test
installation only. The password comes from ATS_OWNER_PASSWORD, never argv.
"""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import ssl
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

STATE = Path("deploy-smoke-state.json")
CV = b"Ada Lovelace\nada.smoke@example.test\nAnalytical engines, 1843.\n"
# The standard antivirus test file, joined here so that no file in the
# repository is one a desktop scanner would quarantine.
EICAR = (
    b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$" + b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
)


class Client:
    def __init__(self, base: str, *, insecure: bool = False) -> None:
        address = urlsplit(base)
        local = address.hostname in {"localhost", "127.0.0.1", "::1"}
        if address.username or address.password or not address.hostname:
            raise ValueError("Use a site URL without credentials.")
        if address.scheme not in {"https", "http"} or (address.scheme == "http" and not local):
            raise ValueError("Public installations must use HTTPS.")
        if insecure and not local:
            raise ValueError("--insecure is limited to loopback test installations.")
        self.base = base.rstrip("/")
        context = ssl.create_default_context()
        if insecure:
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
        self.headers: dict[str, str] = {}
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=context),
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
        )

    def call(
        self, method: str, path: str, body: bytes | None = None, content_type: str = ""
    ) -> tuple[int, bytes]:
        request = urllib.request.Request(self.base + path, data=body, method=method)
        if content_type:
            request.add_header("Content-Type", content_type)
        try:
            with self.opener.open(request, timeout=60) as response:
                self.headers = {key.lower(): value for key, value in response.headers.items()}
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            self.headers = {key.lower(): value for key, value in error.headers.items()}
            return error.code, error.read()

    def json(self, method: str, path: str, payload: object) -> tuple[int, dict[str, Any]]:
        status, body = self.call(method, path, json.dumps(payload).encode(), "application/json")
        return status, json.loads(body or b"{}")

    def upload(self, path: str, filename: str, data: bytes) -> tuple[int, bytes]:
        boundary = uuid.uuid4().hex
        body = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
            f'filename="{filename}"\r\nContent-Type: text/plain\r\n\r\n'
        ).encode() + data + f"\r\n--{boundary}--\r\n".encode()
        return self.call("POST", path, body, f"multipart/form-data; boundary={boundary}")


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"FAILED: {message}")
    print(f"ok    {message}")


def wait_until_up(client: Client, seconds: int = 300) -> None:
    deadline = time.monotonic() + seconds
    while True:
        try:
            status, body = client.call("GET", "/health")
            if status == 200:
                print(f"ok    up: {body.decode()}")
                return
        except OSError:
            pass
        if time.monotonic() > deadline:
            raise SystemExit("FAILED: the installation did not answer /health in time")
        time.sleep(3)


def sign_in(client: Client, email: str, password: str) -> None:
    status, _ = client.json("POST", "/api/auth/login", {"email": email, "password": password})
    expect(status == 200, f"{email} signs in")


def add_candidate(client: Client, first: str) -> str:
    status, profile = client.json(
        "POST",
        "/api/candidates",
        {"first_name": first, "last_name": "Smoke", "email": f"{first.lower()}@example.test"},
    )
    expect(status == 201, f"a candidate, {first}, is added")
    return str(profile["candidate"]["id"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("step", choices=("setup", "later", "restored"))
    parser.add_argument("--email", default=os.environ.get("ATS_OWNER_EMAIL"))
    parser.add_argument("--insecure", action="store_true")
    args = parser.parse_args()
    password = os.environ.get("ATS_OWNER_PASSWORD")
    if not args.email or not password:
        parser.error("Set ATS_OWNER_EMAIL/--email and ATS_OWNER_PASSWORD.")
    try:
        client = Client(args.base, insecure=args.insecure)
    except ValueError as exc:
        parser.error(str(exc))
    step, email = args.step, args.email
    wait_until_up(client)
    status, page = client.call("GET", "/")
    expect(status == 200 and b"<div id=\"root\">" in page, "the web app is served")
    for header in ("x-content-type-options", "referrer-policy", "content-security-policy"):
        expect(bool(client.headers.get(header)), f"{header} is present")
    if args.base.startswith("https://"):
        expect(bool(client.headers.get("strict-transport-security")), "HTTPS has HSTS")
    sign_in(client, email, password)

    if step == "setup":
        candidate = add_candidate(client, "Ada")
        status, body = client.upload(f"/api/candidates/{candidate}/resume", "cv.txt", CV)
        expect(status == 201, "a clean CV is stored")
        document = json.loads(body)["document_id"]
        status, body = client.call(
            "GET", f"/api/candidates/{candidate}/documents/{document}/download"
        )
        expect(status == 200 and body == CV, "the CV reads back unchanged")
        status, body = client.upload(f"/api/candidates/{candidate}/resume", "eicar.txt", EICAR)
        expect(status == 422 and b"virus check" in body, "the EICAR test file is refused")
        STATE.write_text(json.dumps({"candidate": candidate, "document": document}))
    elif step == "later":
        state = json.loads(STATE.read_text())
        state["later"] = add_candidate(client, "Grace")
        STATE.write_text(json.dumps(state))
    elif step == "restored":
        state = json.loads(STATE.read_text())
        status, body = client.call(
            "GET", f"/api/candidates/{state['candidate']}/documents/{state['document']}/download"
        )
        expect(status == 200 and body == CV, "the candidate and their CV are back")
        status, _ = client.call("GET", f"/api/candidates/{state['later']}/profile")
        expect(status == 404, "the candidate added after the backup is gone")
    else:
        raise SystemExit(f"Unknown step {step!r}.")


if __name__ == "__main__":
    main()
