"""Case state machine. The ONLY way to change `Case.state`.

    received -> validated -> planned -> executing -> awaiting_approval -> executing -> verified
    (any non-terminal state) -> escalated

`stage` is a finer-grained, non-authoritative progress marker within a state
(e.g. executing/waiting_for_cleaning vs executing/writing_ready).
"""

from __future__ import annotations

from enum import StrEnum

from careflow_common.domain import CaseState
from sqlalchemy.orm import Session

from app.audit import record_audit
from app.clock import Clock
from app.models import Case

S = CaseState

ALLOWED: dict[CaseState, frozenset[CaseState]] = {
    S.RECEIVED: frozenset({S.VALIDATED, S.ESCALATED}),
    S.VALIDATED: frozenset({S.PLANNED, S.ESCALATED}),
    S.PLANNED: frozenset({S.EXECUTING, S.ESCALATED}),
    S.EXECUTING: frozenset({S.AWAITING_APPROVAL, S.VERIFIED, S.ESCALATED}),
    S.AWAITING_APPROVAL: frozenset({S.EXECUTING, S.ESCALATED}),
    S.VERIFIED: frozenset(),
    S.ESCALATED: frozenset(),
}


class Stage(StrEnum):
    NEW = "new"
    WAITING_FOR_DISCHARGE = "waiting_for_discharge"
    WAITING_FOR_VACANCY = "waiting_for_vacancy"
    READY_FOR_PLANNING = "ready_for_planning"
    PLANNED = "planned"
    WAITING_FOR_CLEANING = "waiting_for_cleaning"
    CLEANING_REPORTED = "cleaning_reported"
    WAITING_FOR_INSPECTION = "waiting_for_inspection"
    SIGNOFF_REPORTED = "signoff_reported"
    INSPECTION_FAILED_REPORTED = "inspection_failed_reported"
    WRITING_READY = "writing_ready"
    DONE = "done"
    ESCALATED = "escalated"


class IllegalTransition(Exception):
    pass


def transition(
    session: Session,
    case: Case,
    to: CaseState,
    *,
    actor: str,
    reason: str,
    clock: Clock,
    stage: Stage | None = None,
) -> None:
    current = CaseState(case.state)
    if to == current:
        if stage:
            case.stage = stage.value
        return
    if to not in ALLOWED[current]:
        record_audit(
            session,
            actor=actor,
            action="case.transition",
            outcome="denied",
            case_id=case.id,
            correlation_id=case.correlation_id,
            policy_version=case.policy_version,
            details={"from": current.value, "to": to.value, "reason": reason},
            now=clock.now(),
        )
        raise IllegalTransition(f"{current.value} -> {to.value}")
    case.state = to
    if stage:
        case.stage = stage.value
    if to.is_terminal:
        case.closed_at = clock.now()
    record_audit(
        session,
        actor=actor,
        action="case.transition",
        outcome="succeeded",
        case_id=case.id,
        correlation_id=case.correlation_id,
        policy_version=case.policy_version,
        details={"from": current.value, "to": to.value, "stage": case.stage, "reason": reason},
        now=clock.now(),
    )
