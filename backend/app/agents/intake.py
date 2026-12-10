"""Intake & Validation agent.

1. Re-validates the envelope (defence in depth; ingest already did).
2. Screens untrusted free text: deterministic screen + LLM hypothesis. Either one flagging a
   clinical request or an instruction-like text escalates the case to staff. The LLM can
   only ever make this MORE conservative.
3. Reconciles the event's fact against authoritative state (EHR / Bed Mgmt / Housekeeping)
   and records it once. Duplicates and stale facts become no-ops.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from careflow_common.domain import BedStatus, CaseState
from careflow_common.events import EventType, validate_event
from sqlalchemy import select

from app.agents.deps import Deps
from app.agents.state import TICK, CaseGraphState
from app.case_ops import SAFETY_FLAG_REF, add_evidence, audit_case
from app.gateway import INSPECTION_SIGNOFF
from app.llm import analyze_notes
from app.models import Approval, ApprovalStatus, Case, EvidenceKind
from app.safety import free_text_of, screen_text
from app.state_machine import Stage, transition
from app.tools import PermanentToolError, ToolError

ACTOR = "agent:intake"
_PRE_TURNOVER = {Stage.NEW, Stage.WAITING_FOR_DISCHARGE, Stage.WAITING_FOR_VACANCY}


def make_intake(deps: Deps):
    def intake(state: CaseGraphState) -> CaseGraphState:
        trail = [*state.get("trail", []), "intake"]
        event = state["event"]
        if event.get("event_type") == TICK:
            return {"intake_done": True, "trail": trail}

        result = validate_event(event, max_future_skew=timedelta(days=3650))
        if not result.ok:
            return {"intake_done": True, "trail": trail,
                    "escalation": {"reason": "INVALID_EVENT", "summary": "event failed re-validation"}}
        env, payload = result.envelope, result.payload
        event_id = env.event_id

        with deps.session_factory() as s:
            case = s.get(Case, uuid.UUID(state["case_id"]))
            if CaseState(case.state).is_terminal:
                return {"intake_done": True, "trail": trail, "event_outcome": "ignored:CASE_CLOSED"}
            if case.state == CaseState.RECEIVED:
                transition(s, case, CaseState.VALIDATED, actor=ACTOR, reason="first event validated", clock=deps.clock)

            add_evidence(s, case, EvidenceKind.SOURCE_FACT, env.source.value,
                         f"Event {env.event_type.value} received", {"event_type": env.event_type.value,
                         "occurred_at": env.occurred_at.isoformat()}, ref=event_id)

            # --- untrusted text screening ---------------------------------------------
            texts = free_text_of(env.payload)
            if texts:
                screen = screen_text(texts)
                analysis = analyze_notes(deps.llm, texts)
                if analysis.ok:
                    a = analysis.value
                    add_evidence(s, case, EvidenceKind.MODEL_HYPOTHESIS, f"llm:{analysis.model}",
                                 f"Notes analysis: clinical={a.contains_clinical_request}, "
                                 f"instruction_like={a.instruction_like_text}",
                                 a.model_dump(mode="json"), ref=event_id)
                else:
                    add_evidence(s, case, EvidenceKind.MODEL_HYPOTHESIS, f"llm:{analysis.model}",
                                 f"Model output discarded ({analysis.error_code}); deterministic screen only",
                                 {"error_code": analysis.error_code}, ref=event_id)
                model_clinical = analysis.ok and analysis.value.contains_clinical_request
                model_instr = analysis.ok and analysis.value.instruction_like_text
                clinical = bool(screen.clinical) or model_clinical
                instruction = bool(screen.injection) or model_instr
                audit_case(s, case, actor=ACTOR, action="intake.screen_text", outcome="flagged" if (clinical or instruction) else "clear",
                           clock=deps.clock, details={"screen_clinical": screen.clinical, "screen_injection": screen.injection,
                           "model_clinical": model_clinical, "model_instruction": model_instr, "model_ok": analysis.ok})
                if clinical or instruction:
                    reason = "CLINICAL_REQUEST" if clinical else "UNTRUSTED_INSTRUCTION"
                    add_evidence(s, case, EvidenceKind.POLICY_DECISION, "policy_gateway",
                                 f"Safety flag: {reason}. No automated action will be taken.",
                                 {"reason": reason, "clinical_topics": screen.clinical, "injection": screen.injection},
                                 ref=SAFETY_FLAG_REF)
                    s.commit()
                    summary = ("Free text in a {} event appears to request a clinical decision ({}). "
                               "Routed to clinical staff; no action taken.").format(
                        env.event_type.value, ", ".join(screen.clinical) or "model-detected") if clinical else (
                        f"Free text in a {env.event_type.value} event contains instruction-like content. "
                        "Treated as untrusted; no action taken.")
                    return {"intake_done": True, "trail": trail, "escalation": {"reason": reason, "summary": summary}}

            # --- fact reconciliation ---------------------------------------------------
            outcome = _apply_fact(deps, s, case, env.event_type, payload, event_id, env.occurred_at)
            audit_case(s, case, actor=ACTOR, action=f"intake.{env.event_type.value}", outcome=outcome or "recorded",
                       clock=deps.clock, details={"event_id": event_id, "stage": case.stage})
            s.commit()
            if outcome == "defer":
                return {"intake_done": True, "trail": trail, "halted": True, "halt_reason": "DEFER"}
            return {"intake_done": True, "trail": trail, "event_outcome": f"ignored:{outcome}" if outcome else None}

    return intake


def _apply_fact(deps: Deps, s, case: Case, et: EventType, p, event_id: str, occurred_at) -> str | None:
    """Return None if the fact was recorded, else an ignore reason (or 'defer')."""
    stage = Stage(case.stage)
    t = deps.tools

    if et == EventType.DISCHARGE_CONFIRMED:
        if case.discharge_at:
            add_evidence(s, case, EvidenceKind.POLICY_DECISION, "reconciler", "Duplicate discharge reconciled (no-op)", ref=event_id)
            return "DUPLICATE_FACT"
        try:
            enc = t.get_encounter(p.encounter_id)
        except PermanentToolError:
            add_evidence(s, case, EvidenceKind.SOURCE_FACT, "sandbox_ehr", "EHR has no such encounter",
                         {"encounter_id": p.encounter_id}, ref=event_id)
            return "EHR_UNKNOWN_ENCOUNTER"
        add_evidence(s, case, EvidenceKind.SOURCE_FACT, "sandbox_ehr", f"EHR encounter status: {enc.status}",
                     {"encounter_id": enc.encounter_id, "status": enc.status, "bed_id": enc.bed_id})
        if enc.status != "discharged" or enc.bed_id != case.bed_id:
            return "EHR_STATE_MISMATCH"
        case.discharge_at = occurred_at
        case.encounter_id = p.encounter_id
        case.ward = case.ward or p.ward

    elif et == EventType.VACANCY_CONFIRMED:
        if case.vacancy_at:
            add_evidence(s, case, EvidenceKind.POLICY_DECISION, "reconciler", "Duplicate vacancy reconciled (no-op)", ref=event_id)
            return "DUPLICATE_FACT"
        bed = t.get_bed(case.bed_id)
        add_evidence(s, case, EvidenceKind.SOURCE_FACT, "bed_management", f"Bed status: {bed.status.value}",
                     {"status": bed.status.value, "isolation_flag": bed.isolation_flag})
        if bed.status != BedStatus.VACANT_DIRTY:
            return "STALE_VACANCY"
        case.vacancy_at = occurred_at
        case.ward = case.ward or p.ward
        # Out-of-order: vacancy before the discharge event. Reconcile with the EHR directly.
        if not case.discharge_at and p.encounter_id:
            case.encounter_id = case.encounter_id or p.encounter_id
            try:
                enc = t.get_encounter(p.encounter_id)
            except ToolError:
                enc = None
            if enc and enc.status == "discharged" and enc.bed_id == case.bed_id:
                case.discharge_at = deps.clock.now()
                add_evidence(s, case, EvidenceKind.SOURCE_FACT, "sandbox_ehr",
                             "Discharge confirmed by authoritative EHR read (event not yet received)",
                             {"encounter_id": enc.encounter_id, "status": enc.status})

    elif et == EventType.CLEANING_COMPLETED:
        if p.work_order_id != case.work_order_id:
            return "WORK_ORDER_MISMATCH"
        if case.cleaned_at:
            return "DUPLICATE_FACT"
        if stage != Stage.WAITING_FOR_CLEANING:
            return "UNEXPECTED_STAGE"
        case.cleaned_at = occurred_at
        case.stage = Stage.CLEANING_REPORTED.value

    elif et in (EventType.INSPECTION_SIGNED_OFF, EventType.INSPECTION_FAILED):
        if p.work_order_id != case.work_order_id:
            return "WORK_ORDER_MISMATCH"
        if stage in (Stage.WAITING_FOR_CLEANING, Stage.CLEANING_REPORTED):
            return "defer"  # inspection arrived before the cleaning event; retry later
        if stage != Stage.WAITING_FOR_INSPECTION:
            return "DUPLICATE_FACT"
        approval = s.execute(select(Approval).where(
            Approval.case_id == case.id, Approval.approval_type == INSPECTION_SIGNOFF,
            Approval.status == ApprovalStatus.PENDING)).scalar()
        if approval is None:
            return "NO_PENDING_APPROVAL"
        approval.evidence_ref = event_id
        approval.decided_by = p.inspector_id
        case.stage = (Stage.SIGNOFF_REPORTED if et == EventType.INSPECTION_SIGNED_OFF
                      else Stage.INSPECTION_FAILED_REPORTED).value

    # Turnover can start only once BOTH discharge and physical vacancy are confirmed.
    if Stage(case.stage) in _PRE_TURNOVER:
        if case.discharge_at and case.vacancy_at:
            case.stage = Stage.READY_FOR_PLANNING.value
        elif case.discharge_at:
            case.stage = Stage.WAITING_FOR_VACANCY.value
        elif case.vacancy_at:
            case.stage = Stage.WAITING_FOR_DISCHARGE.value
    return None
