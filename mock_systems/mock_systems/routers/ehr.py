"""Sandbox EHR: encounter logistics status only (no clinical content of any kind)."""

from __future__ import annotations

from dataclasses import asdict
from typing import Annotated

from careflow_common.domain import ENCOUNTER_ID_PATTERN
from careflow_common.events import EventType
from fastapi import APIRouter, HTTPException, Path
from pydantic import BaseModel, Field

from mock_systems.common import apply_latency, check_outage, emit_event
from mock_systems.state import STATE

router = APIRouter(prefix="/ehr", tags=["sandbox-ehr"])
EncounterIdPath = Annotated[str, Path(pattern=ENCOUNTER_ID_PATTERN)]


def _get(encounter_id: str):
    enc = STATE.seed.encounters.get(encounter_id)
    if enc is None:
        raise HTTPException(status_code=404, detail="encounter not found")
    return enc


@router.get("/encounters")
async def list_encounters(status: str | None = None, ward: str | None = None) -> list[dict]:
    await apply_latency()
    check_outage(STATE.faults.ehr_outage, "sandbox_ehr")
    return [
        asdict(e)
        for e in STATE.seed.encounters.values()
        if (status is None or e.status == status) and (ward is None or e.ward == ward)
    ]


@router.get("/encounters/{encounter_id}")
async def get_encounter(encounter_id: EncounterIdPath) -> dict:
    await apply_latency()
    check_outage(STATE.faults.ehr_outage, "sandbox_ehr")
    return asdict(_get(encounter_id))


class DischargeRequest(BaseModel):
    correlation_id: str | None = None
    # Free text, e.g. to embed a clinical request for the "clinical request" scenario.
    notes: str | None = Field(default=None, max_length=1000)


@router.post("/encounters/{encounter_id}/discharge", tags=["sandbox-actions"])
async def confirm_discharge(
    encounter_id: EncounterIdPath, body: DischargeRequest | None = None, emit: bool = True
) -> dict:
    """Sandbox action: a clinician confirmed discharge (decision made by humans, upstream).

    Note: discharge does NOT vacate the bed. The patient may still be physically present
    until Bed Management confirms vacancy.
    """
    body = body or DischargeRequest()
    check_outage(STATE.faults.ehr_outage, "sandbox_ehr")
    with STATE.lock:
        enc = _get(encounter_id)
        enc.status = "discharged"
    payload = {"bed_id": enc.bed_id, "encounter_id": enc.encounter_id, "ward": enc.ward}
    if body.notes:
        payload["notes"] = body.notes
    return await emit_event(EventType.DISCHARGE_CONFIRMED, payload, correlation_id=body.correlation_id, emit=emit)
