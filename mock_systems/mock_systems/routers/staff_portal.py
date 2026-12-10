"""Mock Staff Portal: the authoritative source of inspection sign-offs (a human action)."""

from __future__ import annotations

from careflow_common.domain import BED_ID_PATTERN, STAFF_ID_PATTERN, WORK_ORDER_ID_PATTERN
from careflow_common.events import EventType
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, model_validator

from mock_systems.common import emit_event
from mock_systems.state import STATE, InspectionRecord, now

router = APIRouter(prefix="/staff-portal", tags=["staff-portal", "sandbox-actions"])


class InspectionRequest(BaseModel):
    bed_id: str = Field(pattern=BED_ID_PATTERN)
    work_order_id: str = Field(pattern=WORK_ORDER_ID_PATTERN)
    inspector_id: str = Field(pattern=STAFF_ID_PATTERN)
    passed: bool
    failure_reasons: list[str] = Field(default_factory=list, max_length=10)
    notes: str | None = Field(default=None, max_length=1000)
    correlation_id: str | None = None

    @model_validator(mode="after")
    def _reasons_required_on_fail(self):
        if not self.passed and not self.failure_reasons:
            raise ValueError("failure_reasons required when passed=false")
        return self


@router.post("/inspections")
async def record_inspection(body: InspectionRequest, emit: bool = True) -> dict:
    """Sandbox action: an inspector signs off (or fails) a cleaned bed."""
    wo = STATE.work_orders.get(body.work_order_id)
    if wo is None or wo.bed_id != body.bed_id:
        raise HTTPException(status_code=404, detail="work order not found for this bed")
    with STATE.lock:
        STATE.inspections.append(InspectionRecord(at=now(), bed_id=body.bed_id, work_order_id=body.work_order_id,
                                                  inspector_id=body.inspector_id, passed=body.passed))
    payload: dict = {"bed_id": body.bed_id, "work_order_id": body.work_order_id, "inspector_id": body.inspector_id}
    if body.passed:
        payload["checklist_passed"] = True
        event_type = EventType.INSPECTION_SIGNED_OFF
    else:
        payload["failure_reasons"] = body.failure_reasons
        event_type = EventType.INSPECTION_FAILED
    if body.notes:
        payload["notes"] = body.notes
    return await emit_event(
        event_type, payload, correlation_id=body.correlation_id or wo.correlation_id, emit=emit
    )
