"""Shared event envelope, typed payloads, and the deterministic event validator.

All inbound events, from any source, are untrusted until `validate_event` says otherwise.
Validation never raises for bad input: it returns a `ValidationResult` with machine-readable
issue codes so the caller can dead-letter the event with a precise reason.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
)

from careflow_common.domain import (
    BED_ID_PATTERN,
    CORRELATION_ID_PATTERN,
    ENCOUNTER_ID_PATTERN,
    EVENT_ID_PATTERN,
    STAFF_ID_PATTERN,
    WARD_PATTERN,
    WORK_ORDER_ID_PATTERN,
    CleaningCategory,
)
from careflow_common.synthetic import find_non_synthetic

SUPPORTED_SCHEMA_VERSIONS: frozenset[str] = frozenset({"1.0"})
CURRENT_SCHEMA_VERSION = "1.0"
DEFAULT_MAX_FUTURE_SKEW = timedelta(minutes=5)


class EventType(StrEnum):
    DISCHARGE_CONFIRMED = "discharge_confirmed"
    VACANCY_CONFIRMED = "vacancy_confirmed"
    CLEANING_COMPLETED = "cleaning_completed"
    INSPECTION_SIGNED_OFF = "inspection_signed_off"
    INSPECTION_FAILED = "inspection_failed"


class EventSource(StrEnum):
    SANDBOX_EHR = "sandbox_ehr"
    BED_MANAGEMENT = "bed_management"
    HOUSEKEEPING = "housekeeping"
    STAFF_PORTAL = "staff_portal"


# Exactly one system is authoritative for each fact. An event claiming a fact from any
# other source is rejected (e.g. housekeeping cannot assert an inspection sign-off).
AUTHORITATIVE_SOURCE: dict[EventType, EventSource] = {
    EventType.DISCHARGE_CONFIRMED: EventSource.SANDBOX_EHR,
    EventType.VACANCY_CONFIRMED: EventSource.BED_MANAGEMENT,
    EventType.CLEANING_COMPLETED: EventSource.HOUSEKEEPING,
    EventType.INSPECTION_SIGNED_OFF: EventSource.STAFF_PORTAL,
    EventType.INSPECTION_FAILED: EventSource.STAFF_PORTAL,
}

# --- Constrained string types ----------------------------------------------------------

EncounterId = Annotated[str, StringConstraints(pattern=ENCOUNTER_ID_PATTERN)]
BedId = Annotated[str, StringConstraints(pattern=BED_ID_PATTERN)]
WardId = Annotated[str, StringConstraints(pattern=WARD_PATTERN)]
StaffId = Annotated[str, StringConstraints(pattern=STAFF_ID_PATTERN)]
WorkOrderId = Annotated[str, StringConstraints(pattern=WORK_ORDER_ID_PATTERN)]
# Free text from external systems. Untrusted: may contain prompt-injection or clinical
# requests. It is length-capped here and must never be acted on directly.
UntrustedText = Annotated[str, StringConstraints(max_length=1000)]


# --- Typed payloads ----------------------------------------------------------------------


class _Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    bed_id: BedId
    notes: UntrustedText | None = None


class DischargeConfirmedPayload(_Payload):
    encounter_id: EncounterId
    ward: WardId


class VacancyConfirmedPayload(_Payload):
    ward: WardId
    encounter_id: EncounterId | None = None


class CleaningCompletedPayload(_Payload):
    work_order_id: WorkOrderId
    cleaning_category: CleaningCategory
    completed_by: StaffId


class InspectionSignedOffPayload(_Payload):
    work_order_id: WorkOrderId
    inspector_id: StaffId
    checklist_passed: Literal[True]


class InspectionFailedPayload(_Payload):
    work_order_id: WorkOrderId
    inspector_id: StaffId
    failure_reasons: list[Annotated[str, StringConstraints(max_length=200)]] = Field(
        min_length=1, max_length=10
    )


PAYLOAD_MODELS: dict[EventType, type[_Payload]] = {
    EventType.DISCHARGE_CONFIRMED: DischargeConfirmedPayload,
    EventType.VACANCY_CONFIRMED: VacancyConfirmedPayload,
    EventType.CLEANING_COMPLETED: CleaningCompletedPayload,
    EventType.INSPECTION_SIGNED_OFF: InspectionSignedOffPayload,
    EventType.INSPECTION_FAILED: InspectionFailedPayload,
}

AnyPayload = (
    DischargeConfirmedPayload
    | VacancyConfirmedPayload
    | CleaningCompletedPayload
    | InspectionSignedOffPayload
    | InspectionFailedPayload
)


# --- Envelope ----------------------------------------------------------------------------


class EventEnvelope(BaseModel):
    """The shared envelope every event travels in."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    event_id: Annotated[str, StringConstraints(pattern=EVENT_ID_PATTERN)]
    source: EventSource
    event_type: EventType
    entity_id: BedId  # the bed this event is about
    occurred_at: AwareDatetime
    schema_version: str
    correlation_id: Annotated[str, StringConstraints(pattern=CORRELATION_ID_PATTERN)]
    payload: dict[str, Any]


# --- Validation --------------------------------------------------------------------------


class IssueCode(StrEnum):
    SCHEMA_INVALID = "SCHEMA_INVALID"
    UNSUPPORTED_VERSION = "UNSUPPORTED_VERSION"
    PAYLOAD_INVALID = "PAYLOAD_INVALID"
    ENTITY_MISMATCH = "ENTITY_MISMATCH"
    NON_AUTHORITATIVE_SOURCE = "NON_AUTHORITATIVE_SOURCE"
    TIMESTAMP_IN_FUTURE = "TIMESTAMP_IN_FUTURE"
    NON_SYNTHETIC_DATA = "NON_SYNTHETIC_DATA"


class ValidationIssue(BaseModel):
    """A validation problem. Never contains the offending *value*, only where and why."""

    model_config = ConfigDict(frozen=True)

    code: IssueCode
    field: str | None = None
    message: str


class ValidationResult(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    envelope: EventEnvelope | None = None
    payload: AnyPayload | None = None
    issues: list[ValidationIssue] = Field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.issues and self.envelope is not None and self.payload is not None

    @property
    def primary_code(self) -> IssueCode | None:
        return self.issues[0].code if self.issues else None


def _issues_from_pydantic(exc: ValidationError, code: IssueCode, prefix: str = "") -> list[ValidationIssue]:
    # Deliberately drop `input` / `ctx` from pydantic errors: they can echo raw values.
    out: list[ValidationIssue] = []
    for err in exc.errors(include_input=False, include_context=False, include_url=False):
        loc = ".".join(str(p) for p in err.get("loc", ()))
        out.append(
            ValidationIssue(code=code, field=f"{prefix}{loc}" if loc else prefix or None, message=err["msg"])
        )
    return out


def validate_event(
    raw: Any,
    *,
    now: datetime | None = None,
    max_future_skew: timedelta = DEFAULT_MAX_FUTURE_SKEW,
) -> ValidationResult:
    """Deterministically validate an untrusted inbound event."""
    if not isinstance(raw, Mapping):
        return ValidationResult(
            issues=[ValidationIssue(code=IssueCode.SCHEMA_INVALID, message="event must be a JSON object")]
        )

    version = raw.get("schema_version")
    if version not in SUPPORTED_SCHEMA_VERSIONS:
        return ValidationResult(
            issues=[
                ValidationIssue(
                    code=IssueCode.UNSUPPORTED_VERSION,
                    field="schema_version",
                    message=f"supported versions: {sorted(SUPPORTED_SCHEMA_VERSIONS)}",
                )
            ]
        )

    try:
        envelope = EventEnvelope.model_validate(dict(raw))
    except ValidationError as exc:
        return ValidationResult(issues=_issues_from_pydantic(exc, IssueCode.SCHEMA_INVALID))

    issues: list[ValidationIssue] = []
    payload: AnyPayload | None = None

    try:
        payload = PAYLOAD_MODELS[envelope.event_type].model_validate(envelope.payload)  # type: ignore[assignment]
    except ValidationError as exc:
        issues.extend(_issues_from_pydantic(exc, IssueCode.PAYLOAD_INVALID, prefix="payload."))

    if payload is not None and payload.bed_id != envelope.entity_id:
        issues.append(
            ValidationIssue(
                code=IssueCode.ENTITY_MISMATCH,
                field="payload.bed_id",
                message="payload.bed_id must equal entity_id",
            )
        )

    expected_source = AUTHORITATIVE_SOURCE[envelope.event_type]
    if envelope.source != expected_source:
        issues.append(
            ValidationIssue(
                code=IssueCode.NON_AUTHORITATIVE_SOURCE,
                field="source",
                message=f"{envelope.event_type.value} is only accepted from {expected_source.value}",
            )
        )

    current = now or datetime.now(UTC)
    if envelope.occurred_at > current + max_future_skew:
        issues.append(
            ValidationIssue(
                code=IssueCode.TIMESTAMP_IN_FUTURE,
                field="occurred_at",
                message="occurred_at is in the future beyond allowed clock skew",
            )
        )

    for path, pattern_name in find_non_synthetic(envelope.payload):
        issues.append(
            ValidationIssue(
                code=IssueCode.NON_SYNTHETIC_DATA,
                field=f"payload.{path}",
                message=f"value resembles real-world data ({pattern_name}); synthetic data only",
            )
        )

    return ValidationResult(envelope=envelope, payload=payload, issues=issues)


def build_event(
    event_type: EventType | str,
    payload: Mapping[str, Any],
    *,
    source: EventSource | str | None = None,
    correlation_id: str | None = None,
    occurred_at: datetime | None = None,
    event_id: str | None = None,
    schema_version: str = CURRENT_SCHEMA_VERSION,
) -> dict[str, Any]:
    """Build a JSON-serialisable event dict. Does NOT validate (so failure scenarios can be built)."""
    et = EventType(event_type)
    return {
        "event_id": event_id or f"evt-{uuid.uuid4()}",
        "source": str(source or AUTHORITATIVE_SOURCE[et]),
        "event_type": et.value,
        "entity_id": payload.get("bed_id"),
        "occurred_at": (occurred_at or datetime.now(UTC)).isoformat(),
        "schema_version": schema_version,
        "correlation_id": correlation_id or f"corr-{uuid.uuid4()}",
        "payload": dict(payload),
    }
