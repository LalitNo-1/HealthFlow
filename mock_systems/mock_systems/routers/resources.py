"""Mock resource availability: cleaning equipment and patient-transport porters."""

from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter

from mock_systems.common import apply_latency
from mock_systems.state import STATE

router = APIRouter(prefix="/resources", tags=["resources"])


@router.get("/equipment")
async def equipment(ward: str | None = None, kind: str | None = None) -> list[dict]:
    await apply_latency()
    return [
        asdict(e)
        for e in STATE.seed.equipment
        if (ward is None or e.ward == ward) and (kind is None or e.kind == kind)
    ]


@router.get("/transport")
async def transport() -> dict:
    await apply_latency()
    porters = [asdict(p) for p in STATE.seed.porters]
    return {"available": sum(p["available"] for p in porters), "porters": porters}
