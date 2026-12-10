"""In-memory state for the mock systems, plus fault injection and an idempotency store."""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from careflow_common.domain import WorkOrderStatus
from pydantic import BaseModel, Field

from mock_systems.seed import SeedData, build_seed


class Faults(BaseModel):
    """Fault injection knobs used by failure scenarios and tests."""

    # Next N writes to the system return 503 (then succeed).
    fail_next_bed_writes: int = Field(default=0, ge=0, le=100)
    fail_next_work_order_writes: int = Field(default=0, ge=0, le=100)
    # Bed status writes return 200 but are silently NOT applied (read-back will mismatch).
    bed_write_silently_dropped: bool = False
    # Whole-connector outages (every request returns 503).
    beds_outage: bool = False
    housekeeping_outage: bool = False
    ehr_outage: bool = False
    latency_ms: int = Field(default=0, ge=0, le=10_000)


@dataclass
class WorkOrder:
    work_order_id: str
    bed_id: str
    ward: str
    cleaning_category: str
    priority: str
    status: WorkOrderStatus
    requested_by: str
    correlation_id: str | None
    assigned_to: str | None
    created_at: datetime
    completed_at: datetime | None = None
    completed_by: str | None = None


@dataclass
class IdempotencyRecord:
    request_hash: str
    status_code: int
    response: dict[str, Any]


@dataclass
class BedWrite:
    """Record of every status write attempt, so tests can prove e.g. 'zero false-ready'."""

    at: datetime
    bed_id: str
    requested_status: str
    applied: bool
    actor: str
    idempotency_key: str


@dataclass
class InspectionRecord:
    """Every inspection recorded by the staff portal (the authoritative sign-off source), so an
    independent check can prove each 'ready' write had a passed inspection before it."""

    at: datetime
    bed_id: str
    work_order_id: str
    inspector_id: str
    passed: bool


def _boot_epoch() -> int:
    # Differs across container restarts so encounter ids don't collide with old backend cases.
    return int(os.environ.get("MOCK_SEED_EPOCH", int(time.time() // 60) % 10000))


@dataclass
class MockState:
    epoch: int = 0
    seed: SeedData = field(default_factory=build_seed)
    work_orders: dict[str, WorkOrder] = field(default_factory=dict)
    idempotency: dict[tuple[str, str], IdempotencyRecord] = field(default_factory=dict)
    bed_writes: list[BedWrite] = field(default_factory=list)
    inspections: list[InspectionRecord] = field(default_factory=list)
    faults: Faults = field(default_factory=Faults)
    wo_counter: int = 0
    lock: threading.RLock = field(default_factory=threading.RLock)

    def next_work_order_id(self) -> str:
        self.wo_counter += 1
        return f"SYN-WO-{self.epoch:04d}-{self.wo_counter:05d}"

    def reset(self, epoch: int | None = None) -> None:
        with self.lock:
            self.epoch = (self.epoch + 1) % 10000 if epoch is None else epoch
            self.seed = build_seed(self.epoch)
            self.work_orders = {}
            self.idempotency = {}
            self.bed_writes = []
            self.inspections = []
            self.faults = Faults()
            self.wo_counter = 0


STATE = MockState(epoch=_boot_epoch())
STATE.seed = build_seed(STATE.epoch)


_clock: Callable[[], datetime] | None = None


def set_clock(fn: Callable[[], datetime] | None) -> None:
    """In-process tests/demo gate: share the backend's fake clock so event times and case times
    are on one timeline. None = wall clock (the default, and always in a running service)."""
    global _clock
    _clock = fn


def now() -> datetime:
    return _clock() if _clock else datetime.now(UTC)
