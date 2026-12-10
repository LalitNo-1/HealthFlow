"""Housekeeping agent: create work orders, track completion, escalate SLA delays."""

from __future__ import annotations

import uuid
from datetime import timedelta

from careflow_common.domain import CaseState, WorkOrderStatus

from app.agents.deps import Deps
from app.agents.state import TICK, CaseGraphState
from app.case_ops import add_evidence, audit_case
from app.clock import as_utc
from app.gateway import INSPECTION_SIGNOFF, Halted, PolicyDenied, WriteFailed
from app.models import Approval, ApprovalStatus, Case, EvidenceKind
from app.state_machine import Stage, transition

ACTOR = "agent:housekeeping"


def make_housekeeping(deps: Deps):
    def housekeeping(state: CaseGraphState) -> CaseGraphState:
        trail = [*state.get("trail", []), "housekeeping"]
        with deps.session_factory() as s:
            case = s.get(Case, uuid.UUID(state["case_id"]))
            stage = Stage(case.stage)

            if stage == Stage.PLANNED:
                try:
                    wo = deps.gateway.create_work_order(
                        s, case, cleaning_category=case.cleaning_category, priority=case.priority or "routine",
                        actor=ACTOR,
                    )
                except Halted as h:
                    return {"trail": trail, "halted": True, "halt_reason": h.decision.reason_code}
                except PolicyDenied as d:
                    return {"trail": trail, "escalation": {"reason": "POLICY_DENIED",
                            "summary": f"Work order denied by policy: {d.decision.reason_code}"}}
                except WriteFailed as w:
                    return {"trail": trail, "escalation": {"reason": "WRITE_FAILED",
                            "summary": f"Housekeeping work order could not be created ({w.code}) after bounded retries"}}
                case.work_order_id = wo.work_order_id
                case.work_order_created_at = deps.clock.now()
                add_evidence(s, case, EvidenceKind.SOURCE_FACT, "housekeeping",
                             f"Work order {wo.work_order_id} created ({wo.cleaning_category.value}, {wo.priority}), "
                             f"assigned to {wo.assigned_to}", wo.model_dump(mode="json"), ref=wo.work_order_id)
                transition(s, case, CaseState.EXECUTING, actor=ACTOR, reason="work order created",
                           clock=deps.clock, stage=Stage.WAITING_FOR_CLEANING)
                s.commit()
                return {"trail": trail}

            if stage == Stage.CLEANING_REPORTED:
                wo = deps.tools.get_work_order(case.work_order_id)
                add_evidence(s, case, EvidenceKind.SOURCE_FACT, "housekeeping",
                             f"Work order {wo.work_order_id} status: {wo.status.value}",
                             {"status": wo.status.value, "completed_by": wo.completed_by}, ref=wo.work_order_id)
                if wo.status != WorkOrderStatus.COMPLETED:
                    s.commit()
                    return {"trail": trail, "escalation": {"reason": "CLEANING_NOT_CONFIRMED",
                            "summary": "Cleaning event received but Housekeeping does not show the work order completed"}}
                due = deps.clock.now() + timedelta(seconds=deps.settings.inspection_timeout_seconds)
                s.add(Approval(case_id=case.id, approval_type=INSPECTION_SIGNOFF, status=ApprovalStatus.PENDING,
                               requested_at=deps.clock.now(), due_at=due))
                audit_case(s, case, actor=ACTOR, action="approval.requested", outcome="pending", clock=deps.clock,
                           details={"approval_type": INSPECTION_SIGNOFF, "due_at": due.isoformat()})
                transition(s, case, CaseState.AWAITING_APPROVAL, actor=ACTOR, reason="cleaning confirmed",
                           clock=deps.clock, stage=Stage.WAITING_FOR_INSPECTION)
                s.commit()
                return {"trail": trail}

            if state["event"].get("event_type") == TICK and stage == Stage.WAITING_FOR_CLEANING:
                created = as_utc(case.work_order_created_at)
                if created and deps.clock.now() >= created + timedelta(seconds=deps.settings.work_order_sla_seconds):
                    wo = deps.tools.get_work_order(case.work_order_id)
                    if wo.status != WorkOrderStatus.COMPLETED:
                        return {"trail": trail, "tick_done": True, "escalation": {"reason": "HOUSEKEEPING_SLA_BREACH",
                                "summary": f"Work order {wo.work_order_id} not completed within SLA "
                                           f"({deps.settings.work_order_sla_seconds}s)"}}
            return {"trail": trail, "tick_done": True}

    return housekeeping
