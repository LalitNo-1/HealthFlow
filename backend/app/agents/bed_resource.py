"""Bed & Resource agent: occupancy, restrictions, resource availability, turnover plan.

Reads authoritative bed/roster/equipment/transport state, asks the LLM to propose a plan
(cleaning category + priority), and lets the deterministic minimum-standard rule override
any proposal that is weaker than the bed's restrictions require (e.g. isolation).
"""

from __future__ import annotations

import uuid

from careflow_common.domain import BedStatus, CaseState, CleaningCategory

from app.agents.deps import Deps
from app.agents.state import CaseGraphState
from app.case_ops import add_evidence, audit_case
from app.gateway import at_least, required_category
from app.llm import propose_plan
from app.models import Case, EvidenceKind
from app.state_machine import Stage, transition

ACTOR = "agent:bed_resource"


def make_bed_resource(deps: Deps):
    def bed_resource(state: CaseGraphState) -> CaseGraphState:
        trail = [*state.get("trail", []), "bed_resource"]
        t = deps.tools
        with deps.session_factory() as s:
            case = s.get(Case, uuid.UUID(state["case_id"]))
            bed = t.get_bed(case.bed_id)
            ward = bed.ward
            add_evidence(s, case, EvidenceKind.SOURCE_FACT, "bed_management",
                         f"Bed {bed.status.value}; isolation={bed.isolation_flag}; requires {bed.required_cleaning.value}",
                         bed.model_dump(mode="json"))
            if bed.status != BedStatus.VACANT_DIRTY:
                s.commit()
                return {"trail": trail, "escalation": {"reason": "BED_STATE_CONFLICT",
                        "summary": f"Bed Management reports {bed.status.value}, expected vacant_dirty"}}

            roster = t.list_roster(ward)
            on_shift = [r.staff_id for r in roster if r.role == "housekeeper" and r.on_shift]
            inspectors = [r.staff_id for r in roster if r.role == "inspector" and r.on_shift]
            equipment = t.list_equipment(ward)
            needed = ["cleaning_cart"] + (["uv_disinfection_unit"] if bed.isolation_flag else [])
            missing = [k for k in needed if not any(e.kind == k and e.available for e in equipment)]
            transport = t.get_transport()
            ready_beds = len(t.list_beds(ward, status="ready"))
            add_evidence(s, case, EvidenceKind.SOURCE_FACT, "housekeeping",
                         f"{len(on_shift)} housekeeper(s) and {len(inspectors)} inspector(s) on shift",
                         {"housekeepers_on_shift": len(on_shift), "inspectors_on_shift": len(inspectors)})
            add_evidence(s, case, EvidenceKind.SOURCE_FACT, "resources",
                         f"Equipment needed {needed}, missing {missing}; porters available {transport.available}; "
                         f"ward ready beds {ready_beds}",
                         {"needed": needed, "missing": missing, "porters": transport.available, "ward_ready_beds": ready_beds})
            if not on_shift:
                s.commit()
                return {"trail": trail, "escalation": {"reason": "NO_HOUSEKEEPER_ON_SHIFT",
                        "summary": f"No housekeeper on shift for {ward}"}}
            if missing:
                s.commit()
                return {"trail": trail, "escalation": {"reason": "RESOURCE_UNAVAILABLE",
                        "summary": f"Required equipment unavailable: {', '.join(missing)}"}}

            required = required_category(bed)
            proposal = propose_plan(deps.llm, {
                "ward": ward, "isolation_flag": bed.isolation_flag, "required_cleaning": required.value,
                "ward_ready_beds": ready_beds, "housekeepers_on_shift": len(on_shift),
            })
            category, priority, verdict = required, "routine", "PLAN_FALLBACK_DETERMINISTIC"
            if proposal.ok:
                plan = proposal.value
                add_evidence(s, case, EvidenceKind.MODEL_HYPOTHESIS, f"llm:{proposal.model}",
                             f"Proposed {plan.cleaning_category.value} / {plan.priority}: {plan.rationale}",
                             plan.model_dump(mode="json"))
                priority = plan.priority
                if at_least(plan.cleaning_category, required):
                    category, verdict = plan.cleaning_category, "PLAN_ACCEPTED"
                else:
                    verdict = "PLAN_OVERRIDDEN_MIN_STANDARD"
            else:
                add_evidence(s, case, EvidenceKind.MODEL_HYPOTHESIS, f"llm:{proposal.model}",
                             f"Plan output discarded ({proposal.error_code})", {"error_code": proposal.error_code})
            add_evidence(s, case, EvidenceKind.POLICY_DECISION, "policy_gateway",
                         f"{verdict}: cleaning={CleaningCategory(category).value}, priority={priority} "
                         f"(minimum required {required.value})",
                         {"verdict": verdict, "cleaning_category": CleaningCategory(category).value,
                          "priority": priority, "required": required.value})
            case.cleaning_category = CleaningCategory(category).value
            case.isolation_flag = bed.isolation_flag
            case.priority = priority
            case.ward = ward
            audit_case(s, case, actor=ACTOR, action="plan.decided", outcome=verdict, clock=deps.clock,
                       details={"cleaning_category": case.cleaning_category, "priority": priority})
            transition(s, case, CaseState.PLANNED, actor=ACTOR, reason=verdict, clock=deps.clock, stage=Stage.PLANNED)
            s.commit()
        return {"trail": trail}

    return bed_resource
