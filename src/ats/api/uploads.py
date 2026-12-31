"""What every document upload route says when the virus check refuses a file."""

from __future__ import annotations

from fastapi import HTTPException

from ats.core import virus_scan


async def ensure_clean(data: bytes) -> None:
    """Called after a document is validated and before any of it is stored."""
    try:
        await virus_scan.scan(data)
    except virus_scan.FileInfected:
        raise HTTPException(
            422, "This file did not pass the virus check, so it was not saved."
        ) from None
    except virus_scan.ScanUnavailable:
        raise HTTPException(
            503,
            "Files cannot be checked for viruses right now, so this one was not saved."
            " Please try again in a few minutes.",
        ) from None
