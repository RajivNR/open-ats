"""What the sign-in page and banner need to know about demo mode (ats.demo)."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from ats import demo
from ats.config import settings

router = APIRouter(tags=["demo"])


class DemoPersona(BaseModel):
    email: str
    name: str
    role: Literal["owner", "admin", "recruiter", "hiring_manager", "interviewer", "limited"]
    description: str


class DemoInfo(BaseModel):
    enabled: bool
    # Public on purpose: these accounts exist only in the demo.
    password: str | None
    personas: list[DemoPersona]
    reset_hour_utc: int | None


@router.get("/demo", response_model=DemoInfo)
async def demo_info() -> DemoInfo:
    """Public. Empty unless DEMO_MODE is on."""
    if not settings().demo_mode:
        return DemoInfo(enabled=False, password=None, personas=[], reset_hour_utc=None)
    return DemoInfo(
        enabled=True,
        password=demo.PASSWORD,
        personas=[
            DemoPersona(email=e, name=n, role=r, description=d)  # type: ignore[arg-type]
            for e, n, r, d in demo.PERSONAS
        ],
        reset_hour_utc=settings().demo_reset_hour_utc,
    )
