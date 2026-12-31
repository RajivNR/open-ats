"""Checking uploaded documents for malware before they are stored.

Candidates, referrers and the team send in files that someone else then opens,
so with VIRUS_SCAN=clamav every document upload is passed to ClamAV first, over
clamd's INSTREAM protocol at CLAMAV_HOST:CLAMAV_PORT. With the scanner switched
on, a file it cannot check is refused rather than stored unchecked. Off, which
is the default for development, files are stored as they are.

Careers site images are not scanned: they are decoded and written out again
(ats.api.routers.careers_design), so nothing of the original file is kept.
Interview recordings come from the browser's own recorder in the team's
meeting, not from a file someone chose.
"""

from __future__ import annotations

import asyncio
import logging
import struct

from ats.config import settings

CHUNK_BYTES = 64 * 1024
log = logging.getLogger("ats.virus_scan")


class ScanUnavailable(Exception):
    """The scanner could not give an answer, so the file was not checked."""


class FileInfected(Exception):
    """The scanner found something. The message is the signature it matched."""


async def scan(data: bytes) -> None:
    """Return if `data` is clean or scanning is off; raise otherwise."""
    cfg = settings()
    if cfg.virus_scan == "off":
        return
    try:
        reply = await asyncio.wait_for(
            _instream(cfg.clamav_host, cfg.clamav_port, data), cfg.clamav_timeout_seconds
        )
    except (OSError, TimeoutError, asyncio.IncompleteReadError) as exc:
        log.error("ClamAV at %s:%s did not answer: %r", cfg.clamav_host, cfg.clamav_port, exc)
        raise ScanUnavailable from exc
    # "stream: OK", "stream: <signature> FOUND", or "<reason> ERROR".
    if reply.endswith(" FOUND"):
        signature = reply.removeprefix("stream:").removesuffix(" FOUND").strip()
        log.warning("Refused an upload that ClamAV matched to %s.", signature)
        raise FileInfected(signature)
    if reply != "stream: OK":
        log.error("ClamAV could not check an upload: %s", reply)
        raise ScanUnavailable(reply)


async def _instream(host: str, port: int, data: bytes) -> str:
    reader, writer = await asyncio.open_connection(host, port)
    try:
        writer.write(b"zINSTREAM\0")
        for start in range(0, len(data), CHUNK_BYTES):
            chunk = data[start : start + CHUNK_BYTES]
            writer.write(struct.pack("!L", len(chunk)) + chunk)
            await writer.drain()
        writer.write(struct.pack("!L", 0))
        await writer.drain()
        reply = await reader.readuntil(b"\0")
    finally:
        writer.close()
        await writer.wait_closed()
    return reply.rstrip(b"\0").decode("utf-8", "replace").strip()
