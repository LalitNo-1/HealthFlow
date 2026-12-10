"""Mock Housekeeping API: work orders and roster.

Deliberately permissive: it will happily create two work orders for the same bed if asked
with two different idempotency keys. Preventing duplicates is HealthFlow's job, and tests
assert on it by counting work orders here.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Annotated, Literal

from careflow_common.domain import (
    BED_ID_PATTERN,
    STAFF_ID_PATTERN,
    WORK_ORDER_ID_PATTERN,
    CleaningCategory,
    WorkOrderStatus,
)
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
from mock_systems.state import STATE, WorkOrder, now

router = APIRouter(prefix="/housekeeping", tags=["housekeeping"])
WorkOrderIdPath = Annotated[str, Path(pattern=WORK_ORDER_ID_PATTERN)]


def _wo_out(wo: WorkOrder) -> dict:
    d = asdict(wo)
    d["status"] = wo.status.value
    for k in ("created_at", "completed_at"):
        d[k] = d[k].isoformat() if d[k] else None
    return d


class WorkOrderCreate(BaseModel):
    bed_id: str = Field(pattern=BED_ID_PATTERN)
    cleaning_category: CleaningCategory
    priority: Literal["routine", "urgent"] = "routine"
    requested_by: str = Field(min_length=1, max_length=64)
    correlation_id: str | None = Field(default=None, max_length=128)


@router.post("/work-orders", status_code=201)
async def create_work_order(
    body: WorkOrderCreate, idem_key: Annotated[str, Depends(require_idempotency_key)]
):
    await apply_latency()
    check_outage(STATE.faults.housekeeping_outage, "housekeeping")
    req = body.model_dump(mode="json")
    with STATE.lock:
        replay = idempotent_lookup("housekeeping:work-orders", idem_key, req)
        if replay is not None:
            return JSONResponse(replay.response, status_code=200, headers={"Idempotent-Replay": "true"})
        bed = STATE.seed.beds.get(body.bed_id)
        if bed is None:
            raise HTTPException(status_code=404, detail="bed not found")
        if STATE.faults.fail_next_work_order_writes > 0:
            STATE.faults.fail_next_work_order_writes -= 1
            raise HTTPException(status_code=503, detail="housekeeping write failed (injected)")

        assignee = next(
            (s.staff_id for s in STATE.seed.roster if s.ward == bed.ward and s.role == "housekeeper" and s.on_shift),
            None,
        )
        wo = WorkOrder(
            work_order_id=STATE.next_work_order_id(),
            bed_id=body.bed_id,
            ward=bed.ward,
            cleaning_category=body.cleaning_category.value,
            priority=body.priority,
            status=WorkOrderStatus.OPEN,
            requested_by=body.requested_by,
            correlation_id=body.correlation_id,
            assigned_to=assignee,
            created_at=now(),
        )
        STATE.work_orders[wo.work_order_id] = wo
        out = _wo_out(wo)
        idempotent_store("housekeeping:work-orders", idem_key, req, 201, out)
        return out


@router.get("/work-orders")
async def list_work_orders(bed_id: str | None = None, status: WorkOrderStatus | None = None) -> list[dict]:
    await apply_latency()
    check_outage(STATE.faults.housekeeping_outage, "housekeeping")
    return [
        _wo_out(w)
        for w in STATE.work_orders.values()
        if (bed_id is None or w.bed_id == bed_id) and (status is None or w.status == status)
    ]


@router.get("/work-orders/{work_order_id}")
async def get_work_order(work_order_id: WorkOrderIdPath) -> dict:
    await apply_latency()
    check_outage(STATE.faults.housekeeping_outage, "housekeeping")
    wo = STATE.work_orders.get(work_order_id)
    if wo is None:
        raise HTTPException(status_code=404, detail="work order not found")
    return _wo_out(wo)


class CompleteRequest(BaseModel):
    completed_by: str = Field(pattern=STAFF_ID_PATTERN)
    notes: str | None = Field(default=None, max_length=1000)


@router.post("/work-orders/{work_order_id}/complete", tags=["sandbox-actions"])
async def complete_work_order(work_order_id: WorkOrderIdPath, body: CompleteRequest, emit: bool = True) -> dict:
    """Sandbox action: housekeeper finished cleaning. Emits `cleaning_completed`."""
    check_outage(STATE.faults.housekeeping_outage, "housekeeping")
    with STATE.lock:
        wo = STATE.work_orders.get(work_order_id)
        if wo is None:
            raise HTTPException(status_code=404, detail="work order not found")
        if wo.status == WorkOrderStatus.CANCELLED:
            raise HTTPException(status_code=409, detail="work order is cancelled")
        wo.status = WorkOrderStatus.COMPLETED
        wo.completed_at = now()
        wo.completed_by = body.completed_by
    payload = {
        "bed_id": wo.bed_id,
        "work_order_id": wo.work_order_id,
        "cleaning_category": wo.cleaning_category,
        "completed_by": body.completed_by,
    }
    if body.notes:
        payload["notes"] = body.notes
    return await emit_event(EventType.CLEANING_COMPLETED, payload, correlation_id=wo.correlation_id, emit=emit)


@router.get("/roster")
async def roster(ward: str | None = None, role: str | None = None) -> list[dict]:
    await apply_latency()
    check_outage(STATE.faults.housekeeping_outage, "housekeeping")
    return [
        asdict(s) for s in STATE.seed.roster if (ward is None or s.ward == ward) and (role is None or s.role == role)
    ]
