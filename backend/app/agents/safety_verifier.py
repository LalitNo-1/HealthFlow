"""Safety & Verifier agent: enforces inspection evidence and approvals, verifies every write.

The bed is marked ready ONLY after:
  1. an inspection_signed_off event from staff_portal for this case's work order,
  2. the inspector is on the ward roster as an on-shift inspector (authoritative read),
  3. the work order is completed in Housekeeping (authoritative read),
  4. the policy gateway authorises the write, and
  5. the read-back shows `ready` (bounded write+verify attempts, otherwise escalate).
"""

from __future__ import annotations

import uuid

from careflow_common.domain import CaseState, WorkOrderStatus
from sqlalchemy import select

from app.agents.deps import Deps
from app.agents.state import TICK, CaseGraphState
from app.case_ops import add_evidence, audit_case
from app.clock import as_utc
from app.gateway import INSPECTION_SIGNOFF, Halted, PolicyDenied, VerificationFailed, WriteFailed
from app.models import Approval, ApprovalStatus, Case, EvidenceKind, InboundEvent
from app.state_machine import Stage, transition

ACTOR = "agent:safety_verifier"


def _approval(s, case: Case, status: ApprovalStatus | None = None) -> Approval | None:
    q = select(Approval).where(Approval.case_id == case.id, Approval.approval_type == INSPECTION_SIGNOFF)
    if status:
        q = q.where(Approval.status == status)
    return s.execute(q.order_by(Approval.requested_at.desc())).scalars().first()


def make_safety_verifier(deps: Deps):
    def safety_verifier(state: CaseGraphState) -> CaseGraphState:
        trail = [*state.get("trail", []), "safety_verifier"]
        with deps.session_factory() as s:
            case = s.get(Case, uuid.UUID(state["case_id"]))
            stage = Stage(case.stage)

            if stage == Stage.SIGNOFF_REPORTED:
                approval = _approval(s, case, ApprovalStatus.PENDING)
                problem = None
                ev = s.execute(select(InboundEvent).where(InboundEvent.event_id == approval.evidence_ref)).scalar() if approval else None
                if ev is None:
                    problem = "SIGNOFF_EVENT_MISSING"
                else:
                    inspector = ev.payload.get("inspector_id")
                    roster = deps.tools.list_roster(case.ward)
                    ok_inspector = any(r.staff_id == inspector and r.role == "inspector" and r.on_shift for r in roster)
                    wo = deps.tools.get_work_order(case.work_order_id)
                    add_evidence(s, case, EvidenceKind.SOURCE_FACT, "housekeeping",
                                 f"Inspector {inspector} rostered as on-shift inspector: {ok_inspector}; "
                                 f"work order {wo.status.value}",
                                 {"inspector_id": inspector, "inspector_valid": ok_inspector, "work_order_status": wo.status.value},
                                 ref=ev.event_id)
                    if not ok_inspector:
                        problem = "INSPECTOR_NOT_AUTHORISED"
                    elif wo.status != WorkOrderStatus.COMPLETED:
                        problem = "WORK_ORDER_NOT_COMPLETED"
                if problem:
                    if approval:
                        approval.status = ApprovalStatus.REJECTED
                        approval.decided_at = deps.clock.now()
                    s.commit()
                    return {"trail": trail, "escalation": {"reason": "SIGNOFF_INVALID",
                            "summary": f"Inspection sign-off rejected: {problem}"}}
                approval.status = ApprovalStatus.APPROVED
                approval.decided_at = deps.clock.now()
                case.signed_off_at = ev.occurred_at
                add_evidence(s, case, EvidenceKind.POLICY_DECISION, "safety_verifier",
                             f"Inspection sign-off accepted (inspector {approval.decided_by})",
                             {"approval_id": str(approval.id)}, ref=ev.event_id)
                audit_case(s, case, actor=ACTOR, action="approval.decided", outcome="approved", clock=deps.clock,
                           details={"approval_id": str(approval.id), "decided_by": approval.decided_by})
                transition(s, case, CaseState.EXECUTING, actor=ACTOR, reason="inspection signed off",
                           clock=deps.clock, stage=Stage.WRITING_READY)
                s.commit()
                return {"trail": trail}

            if stage == Stage.WRITING_READY:
                try:
                    bed = deps.gateway.set_bed_ready(s, case, actor=ACTOR)
                except Halted as h:
                    return {"trail": trail, "halted": True, "halt_reason": h.decision.reason_code}
                except PolicyDenied as d:
                    return {"trail": trail, "escalation": {"reason": "POLICY_DENIED",
                            "summary": f"Ready update denied by policy: {d.decision.reason_code}"}}
                except WriteFailed as w:
                    return {"trail": trail, "escalation": {"reason": "WRITE_FAILED",
                            "summary": f"Bed status write failed ({w.code}) after bounded retries"}}
                except VerificationFailed:
                    return {"trail": trail, "escalation": {"reason": "READBACK_MISMATCH",
                            "summary": f"Bed status read-back did not show 'ready' after "
                                       f"{deps.settings.max_verify_attempts} write+verify attempts"}}
                case = s.get(Case, case.id)
                case.ready_at = deps.clock.now()
                transition(s, case, CaseState.VERIFIED, actor=ACTOR, reason=f"read-back verified ({bed.status.value})",
                           clock=deps.clock, stage=Stage.DONE)
                s.commit()
                return {"trail": trail}

            if stage == Stage.INSPECTION_FAILED_REPORTED:
                approval = _approval(s, case, ApprovalStatus.PENDING)
                if approval:
                    approval.status = ApprovalStatus.REJECTED
                    approval.decided_at = deps.clock.now()
                s.commit()
                return {"trail": trail, "escalation": {"reason": "INSPECTION_FAILED",
                        "summary": "Inspection failed; bed not released. Re-clean needs supervisor review."}}

            if state["event"].get("event_type") == TICK and stage == Stage.WAITING_FOR_INSPECTION:
                approval = _approval(s, case, ApprovalStatus.PENDING)
                if approval and approval.due_at and deps.clock.now() >= as_utc(approval.due_at):
                    approval.status = ApprovalStatus.EXPIRED
                    approval.decided_at = deps.clock.now()
                    audit_case(s, case, actor=ACTOR, action="approval.expired", outcome="expired", clock=deps.clock,
                               details={"approval_id": str(approval.id)})
                    s.commit()
                    return {"trail": trail, "tick_done": True, "escalation": {"reason": "INSPECTION_TIMEOUT",
                            "summary": f"No inspection sign-off within {deps.settings.inspection_timeout_seconds}s; "
                                       "bed NOT marked ready"}}
            return {"trail": trail, "tick_done": True}

    return safety_verifier
