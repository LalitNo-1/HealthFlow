"""Append-only, hash-chained audit writer.

Each entry's hash covers its content plus the previous entry's hash, so any edit or deletion
of a historical row is detectable with `verify_chain`. On PostgreSQL a trigger additionally
blocks UPDATE/DELETE, and writers serialise on an advisory lock so the chain stays linear.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime
from typing import Any

from careflow_common.ids import canonical_json
from careflow_common.logging import correlation_id_var, redact
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models import AuditLog

_AUDIT_CHAIN_LOCK_ID = 7_340_001


def _entry_hash(prev_hash: str | None, body: dict[str, Any]) -> str:
    return hashlib.sha256(f"{prev_hash or ''}|{canonical_json(body)}".encode()).hexdigest()


def _body(entry: AuditLog) -> dict[str, Any]:
    occurred = entry.occurred_at
    if occurred.tzinfo is None:  # SQLite drops tzinfo; values are always written in UTC
        occurred = occurred.replace(tzinfo=UTC)
    return {
        "occurred_at": occurred.isoformat(),
        "case_id": str(entry.case_id) if entry.case_id else None,
        "correlation_id": entry.correlation_id,
        "actor": entry.actor,
        "action": entry.action,
        "outcome": entry.outcome,
        "policy_version": entry.policy_version,
        "details": entry.details,
    }


def record_audit(
    session: Session,
    *,
    actor: str,
    action: str,
    outcome: str,
    case_id: uuid.UUID | None = None,
    correlation_id: str | None = None,
    policy_version: str | None = None,
    details: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> AuditLog:
    """Add an audit entry to the session (caller commits, so it lands atomically with the change)."""
    if session.get_bind().dialect.name == "postgresql":
        session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _AUDIT_CHAIN_LOCK_ID})

    session.flush()
    prev_hash = session.execute(select(AuditLog.entry_hash).order_by(AuditLog.id.desc()).limit(1)).scalar()

    entry = AuditLog(
        occurred_at=(now or datetime.now(UTC)).replace(microsecond=0),
        case_id=case_id,
        correlation_id=correlation_id or correlation_id_var.get(),
        actor=actor,
        action=action,
        outcome=outcome,
        policy_version=policy_version,
        details=redact(details or {}),
        prev_hash=prev_hash,
        entry_hash="",
    )
    entry.entry_hash = _entry_hash(prev_hash, _body(entry))
    session.add(entry)
    session.flush()
    return entry


def verify_chain(session: Session) -> tuple[bool, int | None]:
    """Recompute the chain. Returns (ok, id_of_first_bad_entry)."""
    prev: str | None = None
    for entry in session.execute(select(AuditLog).order_by(AuditLog.id)).scalars():
        if entry.prev_hash != prev or entry.entry_hash != _entry_hash(prev, _body(entry)):
            return False, entry.id
        prev = entry.entry_hash
    return True, None
