"""Route an inbound event to a case, reconciling against authoritative state FIRST.

Deterministic rules (no LLM):
* An open case for the bed exists          -> attach. If the event is for a DIFFERENT encounter
  that the EHR confirms belongs to this bed, the open case is stale: escalate it
  (SUPERSEDED_BY_NEW_ENCOUNTER) and continue as a new turnover.
* No open case:
  - the bed's last case is escalated with an unresolved exception for the SAME encounter
                                            -> HOLD: staff own it; nothing automated happens.
  - cleaning/inspection events              -> ignore (orphan/stale; no turnover in progress).
  - discharge for an encounter we already handled -> ignore (stale duplicate).
  - vacancy while Bed Mgmt says the bed is NOT vacant_dirty -> ignore (stale).
  - otherwise                               -> create a new case.
The partial unique index guarantees at most one open case per bed even under races.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from careflow_common.domain import TERMINAL_CASE_STATES, BedStatus, CaseState
from careflow_common.events import EventType
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agents.deps import Deps
from app.case_ops import add_evidence, audit_case, escalate_case, open_exception_for
from app.models import Case, EvidenceKind
from app.state_machine import Stage
from app.tools import PermanentToolError


@dataclass
class Resolution:
    case_id: uuid.UUID | None
    ignore_reason: str | None = None
    created: bool = False


def _open_case(s: Session, bed_id: str) -> Case | None:
    return s.execute(
        select(Case).where(Case.bed_id == bed_id, Case.state.notin_(list(TERMINAL_CASE_STATES)))
    ).scalar()


def resolve_case(s: Session, deps: Deps, env: dict) -> Resolution:
    bed_id = env["entity_id"]
    et = EventType(env["event_type"])
    payload = env["payload"]
    enc = payload.get("encounter_id")

    case = _open_case(s, bed_id)
    if case is not None:
        if not (enc and case.encounter_id and enc != case.encounter_id):
            return Resolution(case.id)
        # A different encounter for this bed. Only if the EHR (authoritative) confirms that
        # encounter belongs to this bed is our open case stale: hand it to staff, start fresh.
        try:
            current = deps.tools.get_encounter(enc)
        except PermanentToolError:
            return Resolution(None, "ENCOUNTER_MISMATCH")
        if current.bed_id != bed_id:
            return Resolution(None, "ENCOUNTER_MISMATCH")
        escalate_case(s, case, reason="SUPERSEDED_BY_NEW_ENCOUNTER",
                      summary=f"EHR shows a newer encounter for {bed_id}; this turnover never completed here. "
                              "Confirm the bed's real state.", actor="system:reconciler", clock=deps.clock)
        s.commit()

    last = s.execute(select(Case).where(Case.bed_id == bed_id).order_by(Case.created_at.desc(), Case.id)).scalars().first()
    if (
        last is not None
        and last.state == CaseState.ESCALATED
        and open_exception_for(s, last) is not None
        and (enc is None or enc == last.encounter_id)
    ):
        add_evidence(s, last, EvidenceKind.POLICY_DECISION, "reconciler",
                     f"{et.value} held: bed is under staff review (open exception)", ref=env["event_id"])
        audit_case(s, last, actor="system:reconciler", action="event.held", outcome="held", clock=deps.clock,
                   details={"event_id": env["event_id"], "event_type": et.value})
        s.commit()
        return Resolution(None, "BED_HELD_FOR_STAFF")

    if et not in (EventType.DISCHARGE_CONFIRMED, EventType.VACANCY_CONFIRMED):
        return Resolution(None, "NO_OPEN_CASE")

    if enc and s.execute(select(Case.id).where(Case.encounter_id == enc)).first():
        return Resolution(None, "STALE_ENCOUNTER_ALREADY_HANDLED")

    if et == EventType.VACANCY_CONFIRMED and deps.tools.get_bed(bed_id).status != BedStatus.VACANT_DIRTY:
        return Resolution(None, "STALE_VACANCY")

    case = Case(
        bed_id=bed_id, ward=payload.get("ward"), encounter_id=enc, state=CaseState.RECEIVED,
        stage=Stage.NEW.value, policy_version=deps.settings.policy_version, correlation_id=env["correlation_id"],
        created_at=deps.clock.now(),
    )
    s.add(case)
    try:
        s.flush()
    except IntegrityError:  # concurrent creation for the same bed
        s.rollback()
        existing = _open_case(s, bed_id)
        return Resolution(existing.id if existing else None, None if existing else "RACE_LOST")
    audit_case(s, case, actor="system:reconciler", action="case.created", outcome="succeeded", clock=deps.clock,
               details={"bed_id": bed_id, "trigger_event_id": env["event_id"], "event_type": et.value})
    s.commit()
    return Resolution(case.id, created=True)
