"""Small helpers shared by the gateway, agents and worker: evidence, audit, escalation."""

from __future__ import annotations

from typing import Any

from careflow_common.domain import CaseState
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import record_audit
from app.clock import Clock
from app.models import Case, CaseEvidence, EvidenceKind, ExceptionItem, ExceptionStatus
from app.state_machine import Stage, transition

SAFETY_FLAG_REF = "SAFETY_FLAG"

# Who handles which escalation.
ROLE_FOR_REASON: dict[str, str] = {
    "CLINICAL_REQUEST": "clinical_staff",
    "UNTRUSTED_INSTRUCTION": "bed_manager",
    "INSPECTION_TIMEOUT": "housekeeping_supervisor",
    "INSPECTION_FAILED": "housekeeping_supervisor",
    "HOUSEKEEPING_SLA_BREACH": "housekeeping_supervisor",
    "NO_HOUSEKEEPER_ON_SHIFT": "housekeeping_supervisor",
    "RESOURCE_UNAVAILABLE": "housekeeping_supervisor",
}


def role_for(reason: str) -> str:
    return ROLE_FOR_REASON.get(reason, "bed_manager")


def add_evidence(
    session: Session,
    case: Case,
    kind: EvidenceKind,
    source: str,
    summary: str,
    data: dict[str, Any] | None = None,
    ref: str | None = None,
) -> CaseEvidence:
    ev = CaseEvidence(case_id=case.id, kind=kind, source=source, summary=summary[:500], data=data or {}, evidence_ref=ref)
    session.add(ev)
    return ev


def audit_case(
    session: Session, case: Case, *, actor: str, action: str, outcome: str, clock: Clock, details: dict | None = None
) -> None:
    record_audit(
        session,
        actor=actor,
        action=action,
        outcome=outcome,
        case_id=case.id,
        correlation_id=case.correlation_id,
        policy_version=case.policy_version,
        details=details or {},
        now=clock.now(),
    )


def has_safety_flag(session: Session, case: Case) -> bool:
    return (
        session.execute(
            select(CaseEvidence.id).where(
                CaseEvidence.case_id == case.id,
                CaseEvidence.kind == EvidenceKind.POLICY_DECISION,
                CaseEvidence.evidence_ref == SAFETY_FLAG_REF,
            )
        ).first()
        is not None
    )


def open_exception_for(session: Session, case: Case) -> ExceptionItem | None:
    return session.execute(
        select(ExceptionItem).where(
            ExceptionItem.case_id == case.id, ExceptionItem.status != ExceptionStatus.RESOLVED
        )
    ).scalar()


def escalate_case(
    session: Session, case: Case, *, reason: str, summary: str, actor: str, clock: Clock
) -> ExceptionItem | None:
    """Route the case to the staff exception queue and close it as escalated (idempotent)."""
    if CaseState(case.state).is_terminal:
        return None
    item = ExceptionItem(
        case_id=case.id,
        correlation_id=case.correlation_id,
        reason_code=reason,
        summary=summary[:500],
        assigned_role=role_for(reason),
        created_at=clock.now(),
    )
    session.add(item)
    case.escalation_reason = reason
    add_evidence(
        session, case, EvidenceKind.POLICY_DECISION, "policy_gateway",
        f"Escalated to {item.assigned_role}: {reason}", {"reason": reason, "role": item.assigned_role},
    )
    transition(session, case, CaseState.ESCALATED, actor=actor, reason=reason, clock=clock, stage=Stage.ESCALATED)
    audit_case(
        session, case, actor=actor, action="case.escalated", outcome="escalated", clock=clock,
        details={"reason": reason, "assigned_role": item.assigned_role},
    )
    return item
