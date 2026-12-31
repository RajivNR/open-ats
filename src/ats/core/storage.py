"""Where document bytes live.

The S3 API is the target, per ADR 0002, and MinIO covers it locally. The
filesystem backend exists so a contributor can run the intake path without
standing up object storage first, and so tests do not need a bucket.

Keys are content-addressed: two uploads of the same resume land on the same key
and the same bytes are never stored twice. `document.checksum_sha256` is the
column that makes deduplication and reparsing possible.
"""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path
from typing import Any, Protocol

from ats.config import settings


def content_key(org_id: str, checksum: str, filename: str) -> str:
    suffix = Path(filename).suffix.lower()[:12]
    # Sharded so a directory listing stays usable at volume.
    return f"{org_id}/{checksum[:2]}/{checksum}{suffix}"


def checksum(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Storage(Protocol):
    async def put(self, key: str, data: bytes, content_type: str) -> None: ...
    async def get(self, key: str) -> bytes: ...
    async def exists(self, key: str) -> bool: ...
    async def delete(self, key: str) -> None: ...


class FilesystemStorage:
    """Development and test backend. Not for production."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def _path(self, key: str) -> Path:
        target = (self._root / key).resolve()
        root = self._root.resolve()
        # A key comes from our own content_key(), but this is the boundary where
        # a traversal would matter, so it is checked here rather than assumed.
        if not target.is_relative_to(root):
            raise ValueError(f"Refusing to write outside the storage root: {key!r}")
        return target

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        await asyncio.to_thread(self._put, key, data)

    def _put(self, key: str, data: bytes) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    async def get(self, key: str) -> bytes:
        return await asyncio.to_thread(lambda: self._path(key).read_bytes())

    async def exists(self, key: str) -> bool:
        return await asyncio.to_thread(lambda: self._path(key).exists())

    async def delete(self, key: str) -> None:
        # Already gone is the outcome a purge wants, so it is not an error.
        await asyncio.to_thread(lambda: self._path(key).unlink(missing_ok=True))


class S3Storage:
    """Any S3-compatible store, which is the deployment target."""

    def __init__(self, bucket: str, endpoint_url: str | None = None) -> None:
        self._bucket = bucket
        self._endpoint = endpoint_url

    def _client(self) -> Any:
        import boto3

        return boto3.client("s3", endpoint_url=self._endpoint)

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        await asyncio.to_thread(
            lambda: self._client().put_object(
                Bucket=self._bucket, Key=key, Body=data, ContentType=content_type
            )
        )

    async def get(self, key: str) -> bytes:
        return await asyncio.to_thread(self._get, key)

    def _get(self, key: str) -> bytes:
        response = self._client().get_object(Bucket=self._bucket, Key=key)
        stream = response["Body"]
        try:
            body: bytes = stream.read()
            return body
        finally:
            stream.close()

    async def exists(self, key: str) -> bool:
        return await asyncio.to_thread(self._exists, key)

    def _exists(self, key: str) -> bool:
        from botocore.exceptions import ClientError

        try:
            self._client().head_object(Bucket=self._bucket, Key=key)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
                return False
            raise
        return True

    async def delete(self, key: str) -> None:
        # S3 answers a delete of a missing key with success.
        await asyncio.to_thread(lambda: self._client().delete_object(Bucket=self._bucket, Key=key))


def get_storage() -> Storage:
    cfg = settings()
    if cfg.storage_backend == "s3":
        return S3Storage(cfg.s3_bucket, cfg.s3_endpoint_url or None)
    return FilesystemStorage(Path(cfg.storage_root))
