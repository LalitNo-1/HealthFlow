"""Case read APIs and the staff exception queue.

Any signed-in user can read. Acting on an exception (acknowledge / resolve) requires the role
it is assigned to. Resolving records a staff decision and closes the item; it never changes a
bed or a work order (staff do that in the source systems), and the escalated turnover stays
manual: later events for the same encounter are ignored as already handled. The next patient's
turnover in that bed is automated as normal.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from careflow_common.synthetic import find_non_synthetic
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.audit import record_audit
from app.auth import CurrentUser, User
from app.clock import as_utc
from app.config import get_settings
from app.db import get_session
from app.models import (
    ActionReceipt,
    Approval,
    AuditLog,
    Case,
    CaseEvidence,
    ExceptionItem,
    ExceptionStatus,
    Verification,
)

router = APIRouter(tags=["cases"])
SessionDep = Annotated[Session, Depends(get_session)]


def _iso(dt):
    # Always explicit UTC (SQLite hands back naive datetimes), so browsers don't guess a zone.
    return as_utc(dt).isoformat() if dt else None


def case_summary(c: Case) -> dict[str, Any]:
    return {
        "id": str(c.id), "bed_id": c.bed_id, "ward": c.ward, "encounter_id": c.encounter_id,
        "state": c.state.value, "stage": c.stage, "priority": c.priority,
        "cleaning_category": c.cleaning_category, "isolation_flag": c.isolation_flag,
        "work_order_id": c.work_order_id, "escalation_reason": c.escalation_reason,
        "policy_version": c.policy_version, "correlation_id": c.correlation_id,
        "created_at": _iso(c.created_at), "updated_at": _iso(c.updated_at), "closed_at": _iso(c.closed_at),
        "milestones": {
            "discharge_at": _iso(c.discharge_at), "vacancy_at": _iso(c.vacancy_at),
            "work_order_created_at": _iso(c.work_order_created_at), "cleaned_at": _iso(c.cleaned_at),
            "signed_off_at": _iso(c.signed_off_at), "ready_at": _iso(c.ready_at),
        },
    }


@router.get("/cases")
def list_cases(session: SessionDep, _: CurrentUser, bed_id: str | None = None, state: str | None = None, limit: int = 100) -> list[dict]:
    q = select(Case).order_by(Case.created_at.desc()).limit(min(limit, 500))
    if bed_id:
        q = q.where(Case.bed_id == bed_id)
    if state:
        q = q.where(Case.state == state)
    return [case_summary(c) for c in session.execute(q).scalars()]


@router.get("/cases/{case_id}")
def get_case(case_id: uuid.UUID, session: SessionDep, user: CurrentUser) -> dict:
    c = session.get(Case, case_id)
    if c is None:
        raise HTTPException(404, "case not found")
    evidence = session.execute(select(CaseEvidence).where(CaseEvidence.case_id == c.id).order_by(CaseEvidence.id)).scalars()
    receipts = session.execute(select(ActionReceipt).where(ActionReceipt.case_id == c.id).order_by(ActionReceipt.created_at)).scalars()
    verifs = session.execute(select(Verification).where(Verification.case_id == c.id).order_by(Verification.id)).scalars()
    approvals = session.execute(select(Approval).where(Approval.case_id == c.id)).scalars()
    excs = session.execute(select(ExceptionItem).where(ExceptionItem.case_id == c.id)).scalars()
    audit = session.execute(select(AuditLog).where(AuditLog.case_id == c.id).order_by(AuditLog.id)).scalars()
    return case_summary(c) | {
        "evidence": [{"id": e.id, "kind": e.kind.value, "source": e.source, "summary": e.summary,
                      "evidence_ref": e.evidence_ref, "data": e.data, "created_at": _iso(e.created_at)} for e in evidence],
        "receipts": [{"id": str(r.id), "action": r.action, "target": r.target_ref, "idempotency_key": r.idempotency_key,
                      "status": r.status.value, "attempts": r.attempts, "external_ref": r.external_ref,
                      "last_error_code": r.last_error_code} for r in receipts],
        "verifications": [{"check": v.check_name, "expected": v.expected, "observed": v.observed,
                           "result": v.result.value, "checked_at": _iso(v.checked_at)} for v in verifs],
        "approvals": [{"id": str(a.id), "type": a.approval_type, "status": a.status.value, "due_at": _iso(a.due_at),
                       "decided_by": a.decided_by, "evidence_ref": a.evidence_ref} for a in approvals],
        "exceptions": [exception_out(x, user) for x in excs],
        "audit": [{"id": a.id, "at": _iso(a.occurred_at), "actor": a.actor, "action": a.action,
                   "outcome": a.outcome, "details": a.details} for a in audit],
    }


RESOLUTION_CODES = ("handled_manually", "referred_to_clinical_team", "no_action_needed", "duplicate_or_stale")


def can_act(user: User, x: ExceptionItem) -> bool:
    return x.assigned_role in user.roles and x.status != ExceptionStatus.RESOLVED


def exception_out(x: ExceptionItem, user: User, case: Case | None = None) -> dict[str, Any]:
    out = {
        "id": str(x.id), "case_id": str(x.case_id) if x.case_id else None, "reason_code": x.reason_code,
        "assigned_role": x.assigned_role, "status": x.status.value, "summary": x.summary,
        "correlation_id": x.correlation_id, "created_at": _iso(x.created_at),
        "acknowledged_at": _iso(x.acknowledged_at), "acknowledged_by": x.acknowledged_by,
        "resolved_at": _iso(x.resolved_at), "resolved_by": x.resolved_by,
        "resolution_code": x.resolution_code, "resolution_note": x.resolution_note,
        "can_act": can_act(user, x),
    }
    if case is not None:
        out["bed_id"], out["ward"] = case.bed_id, case.ward
    return out


@router.get("/exceptions")
def list_exceptions(
    session: SessionDep, user: CurrentUser, status: ExceptionStatus | None = None, role: str | None = None,
    mine: bool = False,
) -> list[dict]:
    q = (select(ExceptionItem, Case).outerjoin(Case, Case.id == ExceptionItem.case_id)
         .order_by(ExceptionItem.created_at.desc()).limit(500))
    if status:
        q = q.where(ExceptionItem.status == status)
    if role:
        q = q.where(ExceptionItem.assigned_role == role)
    if mine:
        q = q.where(ExceptionItem.assigned_role.in_([r.value for r in user.roles]))
    return [exception_out(x, user, c) for x, c in session.execute(q).all()]


def _load_actionable(session: Session, exc_id: uuid.UUID, user: User) -> ExceptionItem:
    x = session.get(ExceptionItem, exc_id)
    if x is None:
        raise HTTPException(404, "exception not found")
    if x.assigned_role not in user.roles:
        raise HTTPException(403, f"assigned to {x.assigned_role}; your roles: {sorted(user.roles)}")
    if x.status == ExceptionStatus.RESOLVED:
        raise HTTPException(409, "already resolved")
    return x


def _audit_exc(session: Session, x: ExceptionItem, user: User, action: str, details: dict) -> None:
    record_audit(session, actor=user.actor, action=action, outcome="ok", case_id=x.case_id,
                 correlation_id=x.correlation_id, policy_version=get_settings().policy_version,
                 details={"exception_id": str(x.id), "reason_code": x.reason_code} | details)


@router.post("/exceptions/{exc_id}/acknowledge")
def acknowledge_exception(exc_id: uuid.UUID, session: SessionDep, user: CurrentUser) -> dict:
    x = _load_actionable(session, exc_id, user)
    if x.status == ExceptionStatus.OPEN:
        now = datetime.now(UTC)
        # Conditional update: a concurrent resolve wins, we don't overwrite it.
        n = session.execute(update(ExceptionItem).where(ExceptionItem.id == x.id, ExceptionItem.status == ExceptionStatus.OPEN)
                            .values(status=ExceptionStatus.ACKNOWLEDGED, acknowledged_at=now,
                                    acknowledged_by=user.staff_id)).rowcount
        if n:
            _audit_exc(session, x, user, "exception.acknowledge", {})
        session.commit()
        session.refresh(x)
    return exception_out(x, user)


class ResolveBody(BaseModel):
    resolution_code: str = Field(pattern="^(" + "|".join(RESOLUTION_CODES) + ")$")
    note: str | None = Field(default=None, max_length=500)


@router.post("/exceptions/{exc_id}/resolve")
def resolve_exception(exc_id: uuid.UUID, body: ResolveBody, session: SessionDep, user: CurrentUser) -> dict:
    x = _load_actionable(session, exc_id, user)
    note = (body.note or "").strip() or None
    if note and find_non_synthetic(note):
        # Synthetic data only: refuse anything that looks like real identifiers/PHI.
        raise HTTPException(422, "note looks like it contains real personal data; remove it")
    now = datetime.now(UTC)
    n = session.execute(update(ExceptionItem).where(ExceptionItem.id == x.id, ExceptionItem.status != ExceptionStatus.RESOLVED)
                        .values(status=ExceptionStatus.RESOLVED, resolved_at=now, resolved_by=user.staff_id,
                                acknowledged_at=x.acknowledged_at or now,
                                acknowledged_by=x.acknowledged_by or user.staff_id,
                                resolution_code=body.resolution_code, resolution_note=note)).rowcount
    if not n:
        session.rollback()
        raise HTTPException(409, "already resolved")
    # The note itself is never written to the audit log or logs, only that one exists.
    _audit_exc(session, x, user, "exception.resolve", {"resolution_code": body.resolution_code, "has_note": bool(note)})
    session.commit()
    session.refresh(x)
    return exception_out(x, user)
