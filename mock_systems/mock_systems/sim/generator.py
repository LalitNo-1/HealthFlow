"""Deterministic synthetic event-stream generator (for load, KPI baselines and validation tests).

Produces full turnover sequences for many beds with realistic gaps, plus an optional mix of
failure patterns. Generated work-order ids are placeholders (`SYN-WO-GEN-...`) and do not
exist in the mock housekeeping system: this stream exercises ingest/validation/reconciliation,
not the live closed loop (use `careflow-sim run <scenario>` for that).
"""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta
from typing import Any

from careflow_common.events import EventType, build_event

from mock_systems.seed import build_seed

FAILURE_KINDS = ("missing_inspection", "duplicate", "out_of_order", "inspection_failed", "no_vacancy")


def generate_stream(
    count: int,
    *,
    seed: int = 7,
    failure_rate: float = 0.2,
    start: datetime | None = None,
) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    data = build_seed()
    beds = sorted((b for b in data.beds.values() if b.current_encounter_id), key=lambda b: b.bed_id)
    inspectors = {s.ward: s.staff_id for s in data.roster if s.role == "inspector"}
    housekeepers = {}
    for s in data.roster:
        if s.role == "housekeeper" and s.on_shift:
            housekeepers.setdefault(s.ward, s.staff_id)

    t0 = start or datetime(2026, 1, 5, 6, 0, tzinfo=UTC)
    events: list[dict[str, Any]] = []
    for n in range(count):
        bed = beds[n % len(beds)]
        corr = f"corr-gen-{seed}-{n:05d}"
        ids = iter(f"evt-gen-{seed}-{n:05d}-{k}" for k in range(10))
        failure = rng.choice(FAILURE_KINDS) if rng.random() < failure_rate else None

        t = t0 + timedelta(minutes=rng.randint(0, 12 * 60))
        enc = bed.current_encounter_id or f"SYN-ENC-9{n:04d}"
        seq: list[dict[str, Any]] = []
        seq.append(
            build_event(
                EventType.DISCHARGE_CONFIRMED,
                {"bed_id": bed.bed_id, "encounter_id": enc, "ward": bed.ward},
                correlation_id=corr, occurred_at=t, event_id=next(ids),
            )
        )
        if failure == "no_vacancy":
            events.extend(seq)
            continue
        t += timedelta(minutes=rng.randint(10, 90))
        seq.append(
            build_event(
                EventType.VACANCY_CONFIRMED,
                {"bed_id": bed.bed_id, "ward": bed.ward, "encounter_id": enc},
                correlation_id=corr, occurred_at=t, event_id=next(ids),
            )
        )
        wo_id = f"SYN-WO-GEN-{seed}-{n:05d}"
        t += timedelta(minutes=rng.randint(20, 60) + (30 if bed.isolation_flag else 0))
        seq.append(
            build_event(
                EventType.CLEANING_COMPLETED,
                {
                    "bed_id": bed.bed_id,
                    "work_order_id": wo_id,
                    "cleaning_category": bed.required_cleaning.value,
                    "completed_by": housekeepers[bed.ward],
                },
                correlation_id=corr, occurred_at=t, event_id=next(ids),
            )
        )
        t += timedelta(minutes=rng.randint(5, 30))
        if failure == "inspection_failed":
            seq.append(
                build_event(
                    EventType.INSPECTION_FAILED,
                    {
                        "bed_id": bed.bed_id,
                        "work_order_id": wo_id,
                        "inspector_id": inspectors[bed.ward],
                        "failure_reasons": ["residue on bed rail"],
                    },
                    correlation_id=corr, occurred_at=t, event_id=next(ids),
                )
            )
        elif failure != "missing_inspection":
            seq.append(
                build_event(
                    EventType.INSPECTION_SIGNED_OFF,
                    {
                        "bed_id": bed.bed_id,
                        "work_order_id": wo_id,
                        "inspector_id": inspectors[bed.ward],
                        "checklist_passed": True,
                    },
                    correlation_id=corr, occurred_at=t, event_id=next(ids),
                )
            )
        if failure == "duplicate":
            seq.insert(2, dict(seq[1]))  # redeliver vacancy verbatim
        if failure == "out_of_order":
            seq[0], seq[1] = seq[1], seq[0]  # vacancy delivered before discharge
        events.extend(seq)
    return events
