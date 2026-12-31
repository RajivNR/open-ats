"""Storage must release the event loop and distinguish absence from service failures."""

from __future__ import annotations

import io
import threading

import pytest
from botocore.exceptions import ClientError

from ats.core.storage import FilesystemStorage, S3Storage


@pytest.mark.asyncio
async def test_s3_sdk_and_stream_reads_run_outside_event_loop(monkeypatch):
    loop_thread = threading.get_ident()
    threads = []

    class Body(io.BytesIO):
        def read(self, *args):
            threads.append(threading.get_ident())
            return super().read(*args)

    body = Body(b"synthetic document")

    class Client:
        def get_object(self, **kwargs):
            threads.append(threading.get_ident())
            return {"Body": body}

        def put_object(self, **kwargs):
            threads.append(threading.get_ident())

        def head_object(self, **kwargs):
            threads.append(threading.get_ident())

        def delete_object(self, **kwargs):
            threads.append(threading.get_ident())

    store = S3Storage("test-bucket")
    monkeypatch.setattr(store, "_client", lambda: Client())
    await store.put("test-key", b"synthetic document", "text/plain")
    assert await store.get("test-key") == b"synthetic document"
    assert await store.exists("test-key")
    await store.delete("test-key")
    assert threads and all(thread != loop_thread for thread in threads)
    assert body.closed


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "code,missing", [("404", True), ("NoSuchKey", True), ("403", False), ("503", False)]
)
async def test_s3_exists_does_not_hide_permissions_or_outages(monkeypatch, code, missing):
    class Client:
        def head_object(self, **kwargs):
            raise ClientError({"Error": {"Code": code}}, "HeadObject")

    store = S3Storage("test-bucket")
    monkeypatch.setattr(store, "_client", lambda: Client())
    if missing:
        assert await store.exists("test-key") is False
    else:
        with pytest.raises(ClientError):
            await store.exists("test-key")


@pytest.mark.asyncio
async def test_filesystem_roundtrip_and_traversal_refusal(tmp_path, monkeypatch):
    store = FilesystemStorage(tmp_path / "documents")
    loop_thread = threading.get_ident()
    resolve = store._path
    threads = []

    def path(key):
        threads.append(threading.get_ident())
        return resolve(key)

    monkeypatch.setattr(store, "_path", path)
    await store.put("org/synthetic.txt", b"synthetic document", "text/plain")
    assert await store.get("org/synthetic.txt") == b"synthetic document"
    assert await store.exists("org/synthetic.txt")
    await store.delete("org/synthetic.txt")
    await store.delete("org/synthetic.txt")
    assert not await store.exists("org/synthetic.txt")
    assert threads and all(thread != loop_thread for thread in threads)
    with pytest.raises(ValueError, match="outside the storage root"):
        await store.put("../escape.txt", b"refused", "text/plain")
    assert not (tmp_path / "escape.txt").exists()
