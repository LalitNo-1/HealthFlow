"""Shared contracts for CareFlow AI / HealthFlow.

Everything that crosses a service boundary (backend <-> mock systems <-> simulator)
is defined here so the three cannot drift apart.
"""

from careflow_common.domain import (
    BedStatus,
    CaseState,
    CleaningCategory,
    WorkOrderStatus,
)
from careflow_common.events import (
    AUTHORITATIVE_SOURCE,
    SUPPORTED_SCHEMA_VERSIONS,
    EventEnvelope,
    EventSource,
    EventType,
    IssueCode,
    ValidationIssue,
    ValidationResult,
    build_event,
    validate_event,
)

__all__ = [
    "AUTHORITATIVE_SOURCE",
    "SUPPORTED_SCHEMA_VERSIONS",
    "BedStatus",
    "CaseState",
    "CleaningCategory",
    "EventEnvelope",
    "EventSource",
    "EventType",
    "IssueCode",
    "ValidationIssue",
    "ValidationResult",
    "WorkOrderStatus",
    "build_event",
    "validate_event",
]
