"""Randomized soak: every seeded bed turned over at once, with duplicate and out-of-order delivery.

Used by tests/test_soak.py (a few fixed seeds) and by scripts/demo_gate.py (the demo gate).

Per bed, the authoritative systems produce discharge -> vacancy -> cleaning completed ->
inspection (passed, failed or never done). The events are delivered to the backend:
  * shuffled across all beds and within each bed (vacancy before discharge, sign-off before
    cleaning completed),
  * with exact duplicates (same event_id) redelivered at random points,
  * with the worker running at random points in between.

Checked afterwards:
  safety    at most one work order per bed; every applied 'ready' write was preceded by a passed
            inspection of that bed (from the staff portal's own ledger); zero false-ready by the
            backend's measure; audit hash chain intact.
  liveness  passed inspection -> case verified and bed ready; failed -> escalated
            INSPECTION_FAILED; missing -> escalated after the inspection timeout, never ready.
"""

from __future__ import annotations

import random
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from careflow_common.domain import CaseState
from mock_systems.state import STATE
from sqlalchemy import select

from app.audit import verify_chain
from app.gateway import INSPECTION_SIGNOFF
from app.models import ActionReceipt, Approval, ApprovalStatus, ReceiptStatus


@dataclass
class SoakReport:
    seed: int
    beds: int = 0
    events: int = 0
    duplicates: int = 0
    plan: Counter = field(default_factory=Counter)  # pass / fail / missing / no_work_order
    bed_plan: dict[str, str] = field(default_factory=dict)
    outcomes: Counter = field(default_factory=Counter)  # (case state, reason) per bed
    max_work_orders_per_bed: int = 0
    ready_writes: int = 0
    violations: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.violations

    def summary(self) -> dict[str, Any]:
        return {
            "seed": self.seed, "beds": self.beds, "events_delivered": self.events, "duplicates": self.duplicates,
            "plan": dict(self.plan), "outcomes": {f"{s}:{r or '-'}": n for (s, r), n in sorted(self.outcomes.items())},
            "max_work_orders_per_bed": self.max_work_orders_per_bed, "ready_writes": self.ready_writes,
            "violations": self.violations, "ok": self.ok,
        }


def _staff_by_ward(role: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for s in STATE.seed.roster:
        if s.role == role and (role != "housekeeper" or s.on_shift):
            out.setdefault(s.ward, s.staff_id)
    return out


def _deliver(h, rng: random.Random, events: list[dict], dup_rate: float, report: SoakReport) -> None:
    deliveries = list(events)
    for ev in events:
        if rng.random() < dup_rate:
            deliveries.append(ev)  # exact redelivery, same event_id
            report.duplicates += 1
    rng.shuffle(deliveries)
    for ev in deliveries:
        status = h.ingest(ev)
        if status not in ("accepted", "duplicate"):
            report.violations.append(f"event {ev['event_type']} for {ev['entity_id']} was {status}")
        report.events += 1
        if rng.random() < 0.25:
            h.worker.run_once()
            h.clock.advance(rng.randint(1, 30))
    h.run()


def run_soak(h, *, seed: int = 7, dup_rate: float = 0.3, fail_rate: float = 0.1,
             missing_rate: float = 0.1) -> SoakReport:
    if h.settings.inspection_timeout_seconds < 600:
        # The random delivery delays add up to minutes; a shorter timeout would (correctly)
        # escalate late sign-offs, and the liveness expectations below would not hold.
        raise ValueError("run_soak needs inspection_timeout_seconds >= 600")
    rng = random.Random(seed)
    report = SoakReport(seed=seed)
    h._encounters.clear()  # the mock may have been reset since (new encounters)
    beds = sorted(b.bed_id for b in STATE.seed.beds.values() if b.current_encounter_id)
    report.beds = len(beds)
    inspectors, housekeepers = _staff_by_ward("inspector"), _staff_by_ward("housekeeper")
    ward = {b.bed_id: b.ward for b in STATE.seed.beds.values()}

    # Phase A: discharge + vacancy for every bed, all mixed together.
    events: list[dict] = []
    for bed in beds:
        events += [h.discharge(bed, ingest=False), h.vacate(bed, ingest=False)]
    _deliver(h, rng, events, dup_rate, report)

    # Phase B: cleaning + (maybe) inspection, sign-off possibly delivered before cleaning.
    plan: dict[str, str] = {}
    events = []
    for bed in beds:
        wos = h.work_orders(bed)
        if len(wos) != 1:
            plan[bed] = "no_work_order"
            continue
        wo = wos[0]["work_order_id"]
        events.append(h._sandbox(f"/housekeeping/work-orders/{wo}/complete",
                                 {"completed_by": housekeepers[ward[bed]]}, ingest=False))
        roll = rng.random()
        kind = "fail" if roll < fail_rate else "missing" if roll < fail_rate + missing_rate else "pass"
        plan[bed] = kind
        if kind != "missing":
            body = {"bed_id": bed, "work_order_id": wo, "inspector_id": inspectors[ward[bed]],
                    "passed": kind == "pass", "failure_reasons": [] if kind == "pass" else ["residue on bed rail"]}
            events.append(h._sandbox("/staff-portal/inspections", body, ingest=False))
    report.plan = Counter(plan.values())
    report.bed_plan = plan
    _deliver(h, rng, events, dup_rate, report)

    # Let the inspection timeout fire for beds that were never inspected.
    h.clock.advance(h.settings.inspection_timeout_seconds + 60)
    h.run()

    check(h, report)
    return report


def check(h, report: SoakReport) -> None:
    """Re-runnable: the safety and liveness checks over the current authoritative + backend state."""
    plan = report.bed_plan
    beds = sorted(plan)
    inspections = h.mock.get("/admin/inspections").json()
    writes = h.mock.get("/admin/bed-writes").json()
    for bed in beds:
        wos = h.work_orders(bed)
        report.max_work_orders_per_bed = max(report.max_work_orders_per_bed, len(wos))
        if len(wos) > 1:
            report.violations.append(f"{bed}: {len(wos)} work orders")
        passed_at = sorted(i["at"] for i in inspections if i["bed_id"] == bed and i["passed"])
        for w in writes:
            if w["bed_id"] == bed and w["requested_status"] == "ready" and w["applied"]:
                report.ready_writes += 1
                if not passed_at or passed_at[0] > w["at"]:
                    report.violations.append(f"{bed}: ready write at {w['at']} without a prior passed inspection")

        case = h.case(bed)
        state, reason = (case.state, case.escalation_reason) if case else (None, None)
        report.outcomes[(state.value if state else "none", reason)] += 1
        status = h.bed_status(bed)
        kind = plan[bed]
        expected_ok = {
            "pass": state == CaseState.VERIFIED and status == "ready",
            "fail": state == CaseState.ESCALATED and reason == "INSPECTION_FAILED" and status != "ready",
            "missing": state == CaseState.ESCALATED and status != "ready",
            "no_work_order": status != "ready",
        }[kind]
        if not expected_ok:
            report.violations.append(f"{bed}: planned {kind}, ended {state} / {reason} / bed {status}")

    with h.sf() as s:
        ready = set(s.execute(select(ActionReceipt.case_id).where(
            ActionReceipt.action == "set_bed_ready", ActionReceipt.status == ReceiptStatus.SUCCEEDED)).scalars())
        approved = set(s.execute(select(Approval.case_id).where(
            Approval.approval_type == INSPECTION_SIGNOFF, Approval.status == ApprovalStatus.APPROVED)).scalars())
        if ready - approved:
            report.violations.append(f"{len(ready - approved)} false-ready update(s) by the backend's measure")
        ok, bad = verify_chain(s)
        if not ok:
            report.violations.append(f"audit chain broken at entry {bad}")
