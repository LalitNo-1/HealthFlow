"""Test/demo controls: reset, fault injection, write history, connector health."""

from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter
from pydantic import BaseModel

from mock_systems.state import STATE, Faults

router = APIRouter(prefix="/admin", tags=["admin"])


@router.post("/reset")
def reset() -> dict:
    STATE.reset()
    return {"status": "reset", "beds": len(STATE.seed.beds)}


@router.get("/faults", response_model=Faults)
def get_faults() -> Faults:
    return STATE.faults


@router.put("/faults", response_model=Faults)
def set_faults(faults: Faults) -> Faults:
    with STATE.lock:
        STATE.faults = faults
    return STATE.faults


class BedWriteOut(BaseModel):
    at: str
    bed_id: str
    requested_status: str
    applied: bool
    actor: str
    idempotency_key: str


@router.get("/bed-writes", response_model=list[BedWriteOut])
def bed_writes(bed_id: str | None = None) -> list[BedWriteOut]:
    return [
        BedWriteOut(**(asdict(w) | {"at": w.at.isoformat()}))
        for w in STATE.bed_writes
        if bed_id is None or w.bed_id == bed_id
    ]


class InspectionOut(BaseModel):
    at: str
    bed_id: str
    work_order_id: str
    inspector_id: str
    passed: bool


@router.get("/inspections", response_model=list[InspectionOut])
def inspections(bed_id: str | None = None) -> list[InspectionOut]:
    """Inspection ledger (sign-offs and failures), for independent zero-false-ready checks."""
    return [
        InspectionOut(**(asdict(i) | {"at": i.at.isoformat()}))
        for i in STATE.inspections
        if bed_id is None or i.bed_id == bed_id
    ]


def connector_health() -> dict:
    f = STATE.faults
    return {
        "sandbox_ehr": "down" if f.ehr_outage else "up",
        "bed_management": "down" if f.beds_outage else ("degraded" if f.fail_next_bed_writes or f.bed_write_silently_dropped else "up"),
        "housekeeping": "down" if f.housekeeping_outage else ("degraded" if f.fail_next_work_order_writes else "up"),
        "resources": "up",
        "staff_portal": "up",
    }
