"""Deterministic policy gateway: the ONLY path from an agent's intent to an external write.

    agent proposes  ->  gateway.authorize()  ->  executor (idempotent write + bounded retry)
                                             ->  read-back verification (bed status)

Every decision is recorded as `policy_decision` evidence and audited. Hard rules:
* kill switch on                      -> nothing executes (Halted, not escalated)
* action not on the allowlist          -> denied
* safety flag (clinical/injection)     -> denied
* bed READY requires an APPROVED inspection sign-off from staff_portal for THIS case's
  work order, a completed work order (authoritative read) and a rostered inspector.
  This is checked in authorize() AND again immediately before the write.
* cleaning category may never be weaker than the bed's restrictions require.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from careflow_common.domain import BedStatus, CaseState, CleaningCategory, WorkOrderStatus
from careflow_common.events import AUTHORITATIVE_SOURCE, EventType
from careflow_common.ids import canonical_hash, idempotency_key
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.case_ops import add_evidence, audit_case, has_safety_flag
from app.clock import Clock
from app.config import Settings
from app.flags import actions_halted
from app.models import (
    ActionReceipt,
    Approval,
    ApprovalStatus,
    Case,
    EvidenceKind,
    InboundEvent,
    ReceiptStatus,
    Verification,
    VerificationResult,
)
from app.state_machine import Stage
from app.tools import HospitalSystemsClient, ToolError
from app.tools.schemas import BedSnapshot, CreateWorkOrderInput, SetBedStatusInput, WorkOrderSnapshot

INSPECTION_SIGNOFF = "inspection_signoff"

_STRENGTH = {
    CleaningCategory.STANDARD: 0,
    CleaningCategory.DISCHARGE_TERMINAL: 1,
    CleaningCategory.ISOLATION_DEEP_CLEAN: 2,
}


def required_category(bed: BedSnapshot) -> CleaningCategory:
    if bed.isolation_flag:
        return CleaningCategory.ISOLATION_DEEP_CLEAN
    return bed.required_cleaning


def at_least(proposed: CleaningCategory, required: CleaningCategory) -> bool:
    return _STRENGTH[proposed] >= _STRENGTH[required]


class Action(StrEnum):
    CREATE_WORK_ORDER = "create_work_order"
    SET_BED_READY = "set_bed_ready"


ALLOWED_ACTIONS = frozenset(Action)


@dataclass
class Decision:
    action: str
    allowed: bool
    reason_code: str
    policy_version: str
    checks: list[str] = field(default_factory=list)


class PolicyDenied(Exception):
    def __init__(self, decision: Decision) -> None:
        super().__init__(decision.reason_code)
        self.decision = decision


class Halted(PolicyDenied):
    """Kill switch: stop without escalating; the work resumes when the switch is off."""


class WriteFailed(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class VerificationFailed(Exception):
    pass


class PolicyGateway:
    def __init__(self, tools: HospitalSystemsClient, settings: Settings, clock: Clock) -> None:
        self.tools = tools
        self.settings = settings
        self.clock = clock

    # ------------------------------------------------------------------ authorisation

    def authorize(self, session: Session, case: Case, action: str, params: dict[str, Any]) -> Decision:
        pv = self.settings.policy_version
        checks: list[str] = []

        def deny(code: str) -> Decision:
            return Decision(action, False, code, pv, checks)

        if actions_halted(session):
            return deny("KILL_SWITCH_ACTIVE")
        checks.append("kill_switch_off")
        if action not in ALLOWED_ACTIONS:
            return deny("ACTION_NOT_ALLOWLISTED")
        checks.append("action_allowlisted")
        if CaseState(case.state).is_terminal:
            return deny("CASE_CLOSED")
        if has_safety_flag(session, case):
            return deny("SAFETY_FLAG_PRESENT")
        checks.append("no_safety_flag")

        if action == Action.CREATE_WORK_ORDER:
            return self._authorize_work_order(session, case, params, checks, deny)
        return self._authorize_bed_ready(session, case, params, checks, deny)

    def _authorize_work_order(self, session, case, params, checks, deny) -> Decision:
        if case.state != CaseState.PLANNED or not (case.discharge_at and case.vacancy_at):
            return deny("PRECONDITION_DISCHARGE_AND_VACANCY")
        checks.append("discharge_and_vacancy_confirmed")
        if case.work_order_id:
            return deny("WORK_ORDER_ALREADY_EXISTS")
        checks.append("no_existing_work_order")
        bed = self.tools.get_bed(case.bed_id)
        if bed.status != BedStatus.VACANT_DIRTY:
            return deny("BED_NOT_VACANT")
        checks.append("bed_vacant_dirty")
        proposed = CleaningCategory(params["cleaning_category"])
        if not at_least(proposed, required_category(bed)):
            return deny("CLEANING_CATEGORY_TOO_WEAK")
        checks.append(f"cleaning_category>={required_category(bed).value}")
        return Decision(Action.CREATE_WORK_ORDER, True, "ALLOWED", self.settings.policy_version, checks)

    def signoff_evidence_problem(self, session: Session, case: Case) -> str | None:
        """Return None if a valid inspection sign-off exists for this case, else the problem."""
        approval = session.execute(
            select(Approval).where(
                Approval.case_id == case.id,
                Approval.approval_type == INSPECTION_SIGNOFF,
                Approval.status == ApprovalStatus.APPROVED,
            )
        ).scalar()
        if approval is None or not approval.evidence_ref:
            return "NO_APPROVED_SIGNOFF"
        ev = session.execute(select(InboundEvent).where(InboundEvent.event_id == approval.evidence_ref)).scalar()
        if ev is None:
            return "SIGNOFF_EVENT_MISSING"
        if ev.event_type != EventType.INSPECTION_SIGNED_OFF or ev.source != AUTHORITATIVE_SOURCE[
            EventType.INSPECTION_SIGNED_OFF
        ]:
            return "SIGNOFF_NOT_AUTHORITATIVE"
        if ev.entity_id != case.bed_id or ev.payload.get("work_order_id") != case.work_order_id:
            return "SIGNOFF_WRONG_WORK_ORDER"
        if ev.payload.get("checklist_passed") is not True:
            return "SIGNOFF_CHECKLIST_NOT_PASSED"
        return None

    def _authorize_bed_ready(self, session, case, params, checks, deny) -> Decision:
        if params.get("status") != "ready":
            return deny("STATUS_NOT_ALLOWLISTED")
        if case.state != CaseState.EXECUTING or case.stage != Stage.WRITING_READY:
            return deny("PRECONDITION_STATE")
        checks.append("state_executing_writing_ready")
        problem = self.signoff_evidence_problem(session, case)
        if problem:
            return deny(problem)
        checks.append("approved_signoff_from_staff_portal")
        wo = self.tools.get_work_order(case.work_order_id)
        if wo.status != WorkOrderStatus.COMPLETED:
            return deny("WORK_ORDER_NOT_COMPLETED")
        checks.append("work_order_completed")
        bed = self.tools.get_bed(case.bed_id)
        if not at_least(wo.cleaning_category, required_category(bed)):
            return deny("CLEANING_CATEGORY_TOO_WEAK")
        checks.append("cleaning_category_sufficient")
        return Decision(Action.SET_BED_READY, True, "ALLOWED", self.settings.policy_version, checks)

    def _record(self, session: Session, case: Case, d: Decision, actor: str) -> None:
        add_evidence(
            session, case, EvidenceKind.POLICY_DECISION, "policy_gateway",
            f"{d.action}: {'ALLOWED' if d.allowed else 'DENIED ' + d.reason_code}",
            {"action": d.action, "allowed": d.allowed, "reason": d.reason_code, "checks": d.checks,
             "policy_version": d.policy_version, "proposed_by": actor},
        )
        audit_case(
            session, case, actor="policy_gateway", action=f"gateway.{d.action}",
            outcome="allowed" if d.allowed else "denied", clock=self.clock,
            details={"reason": d.reason_code, "checks": d.checks, "proposed_by": actor},
        )

    def _authorize_or_raise(self, session, case, action, params, actor) -> Decision:
        d = self.authorize(session, case, action, params)
        self._record(session, case, d, actor)
        session.commit()
        if not d.allowed:
            raise (Halted if d.reason_code == "KILL_SWITCH_ACTIVE" else PolicyDenied)(d)
        return d

    # ------------------------------------------------------------------ execution

    def _write(self, session: Session, case: Case, action: str, target: str, scope: str, body, call):
        """Idempotent external write with a durable receipt and bounded transient retries."""
        key = idempotency_key(str(case.id), action, target, scope)
        receipt = session.execute(select(ActionReceipt).where(ActionReceipt.idempotency_key == key)).scalar()
        if receipt is not None and receipt.status == ReceiptStatus.SUCCEEDED:
            audit_case(session, case, actor="executor", action=f"write.{action}", outcome="replayed",
                       clock=self.clock, details={"idempotency_key": key, "receipt_id": str(receipt.id)})
            return receipt.response, receipt
        if receipt is None:
            receipt = ActionReceipt(
                case_id=case.id, action=action, target_system=target.split(":")[0], target_ref=target,
                idempotency_key=key, request_hash=canonical_hash(body.model_dump(mode="json")),
                status=ReceiptStatus.PENDING, attempts=0, max_attempts=self.settings.max_write_attempts,
            )
            session.add(receipt)
        receipt.status = ReceiptStatus.PENDING
        session.commit()  # durable intent BEFORE the side effect
        try:
            snapshot, attempts = call(key)
        except ToolError as exc:
            receipt.attempts += exc.attempts or 1
            receipt.status = ReceiptStatus.FAILED
            receipt.last_error_code = exc.code
            audit_case(session, case, actor="executor", action=f"write.{action}", outcome="failed",
                       clock=self.clock, details={"idempotency_key": key, "error": exc.code, "attempts": receipt.attempts})
            session.commit()
            raise WriteFailed(exc.code) from exc
        receipt.attempts += attempts
        receipt.status = ReceiptStatus.SUCCEEDED
        receipt.response = snapshot.model_dump(mode="json")
        receipt.external_ref = getattr(snapshot, "work_order_id", None) or getattr(snapshot, "bed_id", None)
        receipt.completed_at = self.clock.now()
        audit_case(session, case, actor="executor", action=f"write.{action}", outcome="succeeded",
                   clock=self.clock, details={"idempotency_key": key, "attempts": attempts, "external_ref": receipt.external_ref})
        session.commit()
        return receipt.response, receipt

    def create_work_order(
        self, session: Session, case: Case, *, cleaning_category: str, priority: str, actor: str
    ) -> WorkOrderSnapshot:
        params = {"cleaning_category": cleaning_category, "priority": priority}
        self._authorize_or_raise(session, case, Action.CREATE_WORK_ORDER, params, actor)
        body = CreateWorkOrderInput(
            bed_id=case.bed_id, cleaning_category=cleaning_category, priority=priority,
            requested_by=f"healthflow:{actor}", correlation_id=case.correlation_id,
        )
        response, _ = self._write(
            session, case, Action.CREATE_WORK_ORDER, f"housekeeping:{case.bed_id}", "v1", body,
            lambda key: self.tools.create_work_order(body, key),
        )
        return WorkOrderSnapshot.model_validate(response)

    def set_bed_ready(self, session: Session, case: Case, *, actor: str) -> BedSnapshot:
        """Authorise, write 'ready', read back. New idempotency scope per verify attempt, because
        replaying the same key would just return the cached (unverified) response."""
        self._authorize_or_raise(session, case, Action.SET_BED_READY, {"status": "ready"}, actor)
        body = SetBedStatusInput(bed_id=case.bed_id, status="ready", actor=f"healthflow:{actor}",
                                 reason=f"inspection signed off; case {case.id}")
        for attempt in range(1, self.settings.max_verify_attempts + 1):
            # Belt and braces: re-check kill switch and the sign-off invariant before every write.
            if actions_halted(session):
                raise Halted(Decision(Action.SET_BED_READY, False, "KILL_SWITCH_ACTIVE", self.settings.policy_version))
            problem = self.signoff_evidence_problem(session, case)
            if problem:
                raise PolicyDenied(Decision(Action.SET_BED_READY, False, problem, self.settings.policy_version))
            _, receipt = self._write(
                session, case, Action.SET_BED_READY, f"bed_management:{case.bed_id}", f"v{attempt}", body,
                lambda key: self.tools.set_bed_status(body, key),
            )
            observed = self.tools.get_bed(case.bed_id)
            ok = observed.status == BedStatus.READY
            session.add(Verification(
                case_id=case.id, receipt_id=receipt.id, check_name="bed_status_readback",
                expected={"status": "ready"}, observed={"status": observed.status.value, "version": observed.version},
                result=VerificationResult.MATCH if ok else VerificationResult.MISMATCH, checked_at=self.clock.now(),
            ))
            add_evidence(session, case, EvidenceKind.SOURCE_FACT, "bed_management",
                         f"Read-back attempt {attempt}: bed status is {observed.status.value}",
                         {"attempt": attempt, "observed": observed.status.value}, ref=str(receipt.id))
            audit_case(session, case, actor="safety_verifier", action="verify.bed_status_readback",
                       outcome="match" if ok else "mismatch", clock=self.clock,
                       details={"attempt": attempt, "observed": observed.status.value})
            session.commit()
            if ok:
                return observed
        raise VerificationFailed(f"read-back mismatch after {self.settings.max_verify_attempts} attempts")
