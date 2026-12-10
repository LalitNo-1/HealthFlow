"""Domain enums and synthetic identifier formats shared by all services."""

from __future__ import annotations

from enum import StrEnum


class CaseState(StrEnum):
    """Bed-turnover case lifecycle (transitions are enforced by the backend state machine)."""

    RECEIVED = "received"
    VALIDATED = "validated"
    PLANNED = "planned"
    AWAITING_APPROVAL = "awaiting_approval"
    EXECUTING = "executing"
    VERIFIED = "verified"
    ESCALATED = "escalated"

    @property
    def is_terminal(self) -> bool:
        return self in (CaseState.VERIFIED, CaseState.ESCALATED)


TERMINAL_CASE_STATES: frozenset[CaseState] = frozenset({CaseState.VERIFIED, CaseState.ESCALATED})


class BedStatus(StrEnum):
    """Authoritative bed status as held by the (mock) Bed Management system."""

    OCCUPIED = "occupied"
    VACANT_DIRTY = "vacant_dirty"
    CLEANING = "cleaning"
    AWAITING_INSPECTION = "awaiting_inspection"
    READY = "ready"
    BLOCKED = "blocked"


class CleaningCategory(StrEnum):
    STANDARD = "standard"
    DISCHARGE_TERMINAL = "discharge_terminal"
    ISOLATION_DEEP_CLEAN = "isolation_deep_clean"


class WorkOrderStatus(StrEnum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


# --- Synthetic identifier formats -------------------------------------------------
# Every identifier in the system MUST be visibly synthetic. These patterns are enforced
# by the event schemas, so a real MRN / bed number cannot enter the pipeline by accident.

ENCOUNTER_ID_PATTERN = r"^SYN-ENC-\d{4,8}$"
BED_ID_PATTERN = r"^SYN-BED-[A-Z0-9]{1,8}-\d{1,4}$"
WARD_PATTERN = r"^SYN-WARD-[A-Z0-9]{1,8}$"
STAFF_ID_PATTERN = r"^SYN-STAFF-\d{3,6}$"
WORK_ORDER_ID_PATTERN = r"^SYN-WO-[A-Za-z0-9-]{4,40}$"
CORRELATION_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$"
EVENT_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$"
