"""The external installation check must verify certificates and avoid argv secrets."""

from __future__ import annotations

import datetime as dt
import http.server
import importlib.util
import ipaddress
import ssl
import threading
import urllib.error
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID


@pytest.fixture
def smoke():
    path = Path(__file__).resolve().parents[2] / "scripts/deploy_smoke.py"
    spec = importlib.util.spec_from_file_location("deploy_smoke", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_tls_is_verified_and_insecure_is_explicitly_local(smoke, tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(dt.datetime.now(dt.UTC) - dt.timedelta(minutes=1))
        .not_valid_after(dt.datetime.now(dt.UTC) + dt.timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
            ),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    certfile, keyfile = tmp_path / "test.crt", tmp_path / "test.key"
    certfile.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    keyfile.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"synthetic installation")

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certfile, keyfile)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"https://127.0.0.1:{server.server_port}"
        with pytest.raises(urllib.error.URLError):
            smoke.Client(base).call("GET", "/")
        assert smoke.Client(base, insecure=True).call("GET", "/") == (
            200,
            b"synthetic installation",
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    with pytest.raises(ValueError, match="loopback"):
        smoke.Client("https://ats.example", insecure=True)
    with pytest.raises(ValueError, match="HTTPS"):
        smoke.Client("http://ats.example")


def test_password_is_required_from_environment(smoke, monkeypatch):
    monkeypatch.delenv("ATS_OWNER_PASSWORD", raising=False)
    monkeypatch.setenv("ATS_OWNER_EMAIL", "owner@example.test")
    monkeypatch.setattr("sys.argv", ["deploy_smoke.py", "https://ats.example", "setup"])
    with pytest.raises(SystemExit) as exc:
        smoke.main()
    assert exc.value.code == 2
