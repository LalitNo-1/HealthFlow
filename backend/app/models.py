"""SQLAlchemy ORM models for HealthFlow.

Ownership boundaries:
* Bed state, rosters and resources are owned by the external (mock) systems. We never
  store them as truth here; we store *evidence* of what we observed and *receipts* of
  what we did.
* `audit_log` is append-only (DB trigger on PostgreSQL) and hash-chained.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from careflow_common.domain import TERMINAL_CASE_STATES, CaseState
from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# none_as_null: Python None is stored as SQL NULL (not JSON "null"), so `IS NULL` queries are truthful.
JsonType = JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql")
BigIntPK = BigInteger().with_variant(Integer(), "sqlite")


def _enum(enum_cls: type[StrEnum], name: str) -> Enum:
    # Stored as VARCHAR + CHECK constraint (portable across Postgres and SQLite).
    return Enum(
        enum_cls,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=32,
        values_callable=lambda e: [m.value for m in e],
        validate_strings=True,
    )


class Base(DeclarativeBase):
    pass


# --- Enums local to persistence ---------------------------------------------------------


class InboxStatus(StrEnum):
    ACCEPTED = "accepted"  # validated, waiting for the agent loop
    PROCESSED = "processed"  # consumed by a case
    IGNORED = "ignored"  # reconciled as stale / no-op against authoritative state


class DeadLetterStatus(StrEnum):
    OPEN = "open"
    REPLAYED = "replayed"
    DISCARDED = "discarded"


class EvidenceKind(StrEnum):
    SOURCE_FACT = "source_fact"  # observed from an authoritative system
    MODEL_HYPOTHESIS = "model_hypothesis"  # proposed by the LLM; never authorises anything
    POLICY_DECISION = "policy_decision"  # deterministic gateway outcome


class ReceiptStatus(StrEnum):
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    ABANDONED = "abandoned"


class VerificationResult(StrEnum):
    MATCH = "match"
    MISMATCH = "mismatch"
    ERROR = "error"


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"


class ExceptionStatus(StrEnum):
    OPEN = "open"
    ACKNOWLEDGED = "acknowledged"
    RESOLVED = "resolved"


def _uuid() -> uuid.UUID:
    return uuid.uuid4()


TS = DateTime(timezone=True)
_TERMINAL_SQL = ", ".join(f"'{s.value}'" for s in sorted(TERMINAL_CASE_STATES))
OPEN_CASE_PREDICATE = f"state NOT IN ({_TERMINAL_SQL})"


# --- Tables -----------------------------------------------------------------------------


class InboundEvent(Base):
    __tablename__ = "inbound_events"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(TS, nullable=False)
    received_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    schema_version: Mapped[str] = mapped_column(String(8), nullable=False)
    correlation_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JsonType, nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[InboxStatus] = mapped_column(
        _enum(InboxStatus, "inbox_status"), nullable=False, default=InboxStatus.ACCEPTED
    )
    case_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("cases.id"), nullable=True, index=True)
    processed_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    # Worker bookkeeping (Phase 2): delivery attempts and why an event was ignored/failed.
    delivery_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    outcome_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Phase 4 outbox relay: when the event was handed to Azure Service Bus (queue_backend=servicebus).
    published_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    # Supervised dead-letter replays of this event (0 = original delivery).
    replay_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    __table_args__ = (
        Index("ix_inbound_events_entity_occurred", "entity_id", "occurred_at"),
        Index("ix_inbound_events_status", "status"),
    )


class DeadLetter(Base):
    __tablename__ = "dead_letters"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    event_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    correlation_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    event_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    reason_code: Mapped[str] = mapped_column(String(40), nullable=False)
    issues: Mapped[list[dict[str, Any]]] = mapped_column(JsonType, nullable=False)
    # Raw body is kept for operator review ONLY when it passed the synthetic-data guard.
    raw_body: Mapped[dict[str, Any] | None] = mapped_column(JsonType, nullable=True)
    raw_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    received_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    status: Mapped[DeadLetterStatus] = mapped_column(
        _enum(DeadLetterStatus, "dead_letter_status"), nullable=False, default=DeadLetterStatus.OPEN
    )
    resolved_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Why it was replayed/discarded (operator text, synthetic-data guarded).
    resolution_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)


class Case(Base):
    __tablename__ = "cases"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    bed_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    ward: Mapped[str | None] = mapped_column(String(32), nullable=True)
    encounter_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    state: Mapped[CaseState] = mapped_column(
        _enum(CaseState, "case_state"), nullable=False, default=CaseState.RECEIVED
    )
    policy_version: Mapped[str] = mapped_column(String(32), nullable=False)
    correlation_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    cleaning_category: Mapped[str | None] = mapped_column(String(32), nullable=True)
    isolation_flag: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    escalation_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Phase 2: progress + authoritative milestone timestamps (also feed the KPI dashboard).
    stage: Mapped[str] = mapped_column(String(40), nullable=False, default="new", server_default="new")
    priority: Mapped[str | None] = mapped_column(String(16), nullable=True)
    work_order_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    discharge_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    vacancy_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    work_order_created_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    cleaned_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    signed_off_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    ready_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        TS, nullable=False, server_default=func.now(), onupdate=func.now()
    )
    closed_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    row_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    evidence: Mapped[list[CaseEvidence]] = relationship(back_populates="case", order_by="CaseEvidence.id")
    receipts: Mapped[list[ActionReceipt]] = relationship(back_populates="case")

    __mapper_args__ = {"version_id_col": row_version}  # noqa: RUF012 - SQLAlchemy declarative config

    __table_args__ = (
        # At most ONE open turnover case per bed: a DB-level backstop against duplicate
        # events spawning parallel cases (and therefore duplicate work orders).
        Index(
            "uq_cases_one_open_per_bed",
            "bed_id",
            unique=True,
            postgresql_where=text(OPEN_CASE_PREDICATE),
            sqlite_where=text(OPEN_CASE_PREDICATE),
        ),
        Index("ix_cases_state", "state"),
        Index("ix_cases_encounter_id", "encounter_id"),
    )


class CaseEvidence(Base):
    __tablename__ = "case_evidence"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id"), nullable=False, index=True)
    kind: Mapped[EvidenceKind] = mapped_column(_enum(EvidenceKind, "evidence_kind"), nullable=False)
    source: Mapped[str] = mapped_column(String(64), nullable=False)  # e.g. bed_management, llm:fake
    evidence_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)  # event_id, receipt id
    summary: Mapped[str] = mapped_column(String(500), nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(JsonType, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())

    case: Mapped[Case] = relationship(back_populates="evidence")


class ActionReceipt(Base):
    __tablename__ = "action_receipts"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id"), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(48), nullable=False)
    target_system: Mapped[str] = mapped_column(String(32), nullable=False)
    target_ref: Mapped[str] = mapped_column(String(64), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[ReceiptStatus] = mapped_column(
        _enum(ReceiptStatus, "receipt_status"), nullable=False, default=ReceiptStatus.PENDING
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    external_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    response: Mapped[dict[str, Any] | None] = mapped_column(JsonType, nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        TS, nullable=False, server_default=func.now(), onupdate=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)

    case: Mapped[Case] = relationship(back_populates="receipts")


class Verification(Base):
    __tablename__ = "verifications"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id"), nullable=False, index=True)
    receipt_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("action_receipts.id"), nullable=True)
    check_name: Mapped[str] = mapped_column(String(48), nullable=False)
    expected: Mapped[dict[str, Any]] = mapped_column(JsonType, nullable=False)
    observed: Mapped[dict[str, Any] | None] = mapped_column(JsonType, nullable=True)
    result: Mapped[VerificationResult] = mapped_column(
        _enum(VerificationResult, "verification_result"), nullable=False
    )
    checked_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())


class Approval(Base):
    __tablename__ = "approvals"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id"), nullable=False, index=True)
    approval_type: Mapped[str] = mapped_column(String(40), nullable=False)  # e.g. inspection_signoff
    status: Mapped[ApprovalStatus] = mapped_column(
        _enum(ApprovalStatus, "approval_status"), nullable=False, default=ApprovalStatus.PENDING
    )
    requested_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    due_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    evidence_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)

    __table_args__ = (Index("ix_approvals_status", "status"),)


class ExceptionItem(Base):
    """Staff exception queue: anything the automation will not (or may not) resolve itself."""

    __tablename__ = "exception_queue"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("cases.id"), nullable=True, index=True)
    correlation_id: Mapped[str] = mapped_column(String(128), nullable=False)
    reason_code: Mapped[str] = mapped_column(String(48), nullable=False)
    summary: Mapped[str] = mapped_column(String(500), nullable=False)
    assigned_role: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[ExceptionStatus] = mapped_column(
        _enum(ExceptionStatus, "exception_status"), nullable=False, default=ExceptionStatus.OPEN
    )
    created_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    acknowledged_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    acknowledged_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    resolution_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # Staff-entered short note. Screened by the synthetic-data guard; never logged.
    resolution_note: Mapped[str | None] = mapped_column(String(500), nullable=True)

    __table_args__ = (Index("ix_exception_queue_status", "status"),)


class AuditLog(Base):
    """Append-only, hash-chained audit trail."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    occurred_at: Mapped[datetime] = mapped_column(TS, nullable=False)
    case_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("cases.id"), nullable=True, index=True)
    correlation_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    actor: Mapped[str] = mapped_column(String(64), nullable=False)  # system:ingest, agent:intake, staff:...
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    policy_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    details: Mapped[dict[str, Any]] = mapped_column(JsonType, nullable=False, default=dict)
    prev_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    entry_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class SystemFlag(Base):
    """Operational switches. `kill_switch` and `queue_paused` are checked before every action."""

    __tablename__ = "system_flags"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    updated_by: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    updated_at: Mapped[datetime] = mapped_column(
        TS, nullable=False, server_default=func.now(), onupdate=func.now()
    )


class ServiceHeartbeat(Base):
    """Liveness of background services (the worker), shown on the connector-health screen."""

    __tablename__ = "service_heartbeats"

    service: Mapped[str] = mapped_column(String(64), primary_key=True)
    last_seen_at: Mapped[datetime] = mapped_column(TS, nullable=False)
    details: Mapped[dict[str, Any] | None] = mapped_column(JsonType, nullable=True)


KILL_SWITCH = "kill_switch"
QUEUE_PAUSED = "queue_paused"
KNOWN_FLAGS = (KILL_SWITCH, QUEUE_PAUSED)
