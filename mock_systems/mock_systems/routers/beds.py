"""Mock Bed Management API (authoritative for bed status)."""

from __future__ import annotations

from dataclasses import asdict
from typing import Annotated

from careflow_common.domain import BED_ID_PATTERN, BedStatus
from careflow_common.events import EventType
from fastapi import APIRouter, Depends, HTTPException, Path
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from mock_systems.common import (
    apply_latency,
    check_outage,
    emit_event,
    idempotent_lookup,
    idempotent_store,
    require_idempotency_key,
)
from mock_systems.state import STATE, BedWrite, now

router = APIRouter(prefix="/beds", tags=["bed-management"])
BedIdPath = Annotated[str, Path(pattern=BED_ID_PATTERN)]


def _bed_out(bed) -> dict:
    d = asdict(bed)
    d["status"] = bed.status.value
    d["required_cleaning"] = bed.required_cleaning.value
    return d


def _get_bed(bed_id: str):
    bed = STATE.seed.beds.get(bed_id)
    if bed is None:
        raise HTTPException(status_code=404, detail="bed not found")
    return bed


@router.get("")
async def list_beds(ward: str | None = None, status: BedStatus | None = None) -> list[dict]:
    await apply_latency()
    check_outage(STATE.faults.beds_outage, "bed_management")
    beds = STATE.seed.beds.values()
    return [
        _bed_out(b) for b in beds if (ward is None or b.ward == ward) and (status is None or b.status == status)
    ]


@router.get("/{bed_id}")
async def get_bed(bed_id: BedIdPath) -> dict:
    await apply_latency()
    check_outage(STATE.faults.beds_outage, "bed_management")
    return _bed_out(_get_bed(bed_id))


class BedStatusUpdate(BaseModel):
    status: BedStatus
    actor: str = Field(min_length=1, max_length=64)
    expected_version: int | None = Field(default=None, ge=1)
    reason: str | None = Field(default=None, max_length=200)


@router.put("/{bed_id}/status")
async def update_bed_status(
    bed_id: BedIdPath,
    body: BedStatusUpdate,
    idem_key: Annotated[str, Depends(require_idempotency_key)],
):
    await apply_latency()
    check_outage(STATE.faults.beds_outage, "bed_management")
    scope = f"beds:status:{bed_id}"
    req = body.model_dump(mode="json")
    with STATE.lock:
        replay = idempotent_lookup(scope, idem_key, req)
        if replay is not None:
            return JSONResponse(replay.response, status_code=replay.status_code, headers={"Idempotent-Replay": "true"})

        bed = _get_bed(bed_id)
        if STATE.faults.fail_next_bed_writes > 0:
            STATE.faults.fail_next_bed_writes -= 1
            raise HTTPException(status_code=503, detail="bed_management write failed (injected)")
        if body.expected_version is not None and body.expected_version != bed.version:
            raise HTTPException(status_code=409, detail=f"version conflict (current={bed.version})")

        applied = not STATE.faults.bed_write_silently_dropped
        if applied:
            bed.status = body.status
            bed.version += 1
            if body.status in (BedStatus.READY, BedStatus.VACANT_DIRTY, BedStatus.CLEANING):
                bed.current_encounter_id = None
        STATE.bed_writes.append(BedWrite(now(), bed_id, body.status.value, applied, body.actor, idem_key))

        # A silently-dropped write still *claims* success - that is the point of the fault.
        response = _bed_out(bed) | {"status": body.status.value}
        idempotent_store(scope, idem_key, req, 200, response)
        return response


class VacateRequest(BaseModel):
    correlation_id: str | None = None
    notes: str | None = Field(default=None, max_length=1000)


@router.post("/{bed_id}/vacate", tags=["sandbox-actions"])
async def vacate_bed(bed_id: BedIdPath, body: VacateRequest | None = None, emit: bool = True) -> dict:
    """Sandbox action: the patient has physically left the bed. Emits `vacancy_confirmed`."""
    body = body or VacateRequest()
    check_outage(STATE.faults.beds_outage, "bed_management")
    with STATE.lock:
        bed = _get_bed(bed_id)
        encounter_id = bed.current_encounter_id
        bed.status = BedStatus.VACANT_DIRTY
        bed.current_encounter_id = None
        bed.version += 1
    payload = {"bed_id": bed_id, "ward": bed.ward}
    if encounter_id:
        payload["encounter_id"] = encounter_id
    if body.notes:
        payload["notes"] = body.notes
    return await emit_event(EventType.VACANCY_CONFIRMED, payload, correlation_id=body.correlation_id, emit=emit)
