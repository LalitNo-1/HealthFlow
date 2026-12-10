"""Event ingest: validate -> store idempotently by event_id, or dead-letter.

This is the only entry point for external events. It is deterministic and does not call
the LLM. Case processing (Phase 2) consumes `inbound_events` rows with status=accepted.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from careflow_common.events import IssueCode, validate_event
from careflow_common.ids import canonical_hash
from careflow_common.logging import log
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit import record_audit
from app.config import get_settings
from app.models import DeadLetter, InboundEvent

logger = logging.getLogger("healthflow.ingest")

EVENT_ID_CONFLICT = "EVENT_ID_CONFLICT"
INVALID_JSON = "INVALID_JSON"


@dataclass
class IngestOutcome:
    status: str  # accepted | duplicate | dead_lettered
    event_id: str | None
    correlation_id: str | None
    reason_code: str | None = None
    issues: list[dict[str, Any]] = field(default_factory=list)
    dead_letter_id: int | None = None


def _dead_letter(
    session: Session,
    *,
    raw: Any,
    raw_bytes: bytes,
    reason_code: str,
    issues: list[dict[str, Any]],
) -> IngestOutcome:
    raw_dict = raw if isinstance(raw, dict) else None
    contains_non_synthetic = any(i.get("code") == IssueCode.NON_SYNTHETIC_DATA for i in issues)

    def _s(key: str, maxlen: int) -> str | None:
        v = raw_dict.get(key) if raw_dict else None
        return v[:maxlen] if isinstance(v, str) else None

    dl = DeadLetter(
        event_id=_s("event_id", 128),
        correlation_id=_s("correlation_id", 128),
        source=_s("source", 32),
        event_type=_s("event_type", 40),
        reason_code=reason_code,
        issues=issues,
        # Never retain a body that tripped the synthetic-data guard.
        raw_body=None if contains_non_synthetic else raw_dict,
        raw_hash=canonical_hash(raw_bytes.decode("utf-8", "replace")),
    )
    session.add(dl)
    session.flush()
    record_audit(
        session,
        actor="system:ingest",
        action="event.dead_lettered",
        outcome="rejected",
        correlation_id=dl.correlation_id,
        details={"dead_letter_id": dl.id, "event_id": dl.event_id, "reason_code": reason_code},
    )
    session.commit()
    log(
        logger,
        "event dead-lettered",
        level=logging.WARNING,
        # Unparseable events have no id of their own; keep the request's (from the middleware).
        **({"correlation_id": dl.correlation_id} if dl.correlation_id else {}),
        event_id=dl.event_id,
        reason_code=reason_code,
        issue_codes=sorted({i["code"] for i in issues}),
    )
    return IngestOutcome(
        status="dead_lettered",
        event_id=dl.event_id,
        correlation_id=dl.correlation_id,
        reason_code=reason_code,
        issues=issues,
        dead_letter_id=dl.id,
    )


def ingest_event(session: Session, raw_bytes: bytes, *, now: datetime | None = None) -> IngestOutcome:
    try:
        raw = json.loads(raw_bytes)
    except (ValueError, UnicodeDecodeError):
        return _dead_letter(
            session,
            raw=None,
            raw_bytes=raw_bytes,
            reason_code=INVALID_JSON,
            issues=[{"code": INVALID_JSON, "field": None, "message": "body is not valid JSON"}],
        )

    settings = get_settings()
    result = validate_event(raw, now=now, max_future_skew=timedelta(seconds=settings.max_future_skew_seconds))
    if not result.ok:
        issues = [i.model_dump(mode="json") for i in result.issues]
        return _dead_letter(
            session, raw=raw, raw_bytes=raw_bytes, reason_code=str(result.primary_code), issues=issues
        )

    env = result.envelope
    assert env is not None
    payload_hash = canonical_hash(env.payload)

    existing = session.execute(select(InboundEvent).where(InboundEvent.event_id == env.event_id)).scalar()
    if existing is None:
        row = InboundEvent(
            event_id=env.event_id,
            source=env.source.value,
            event_type=env.event_type.value,
            entity_id=env.entity_id,
            occurred_at=env.occurred_at,
            received_at=now or datetime.now(UTC),
            schema_version=env.schema_version,
            correlation_id=env.correlation_id,
            payload=env.payload,
            payload_hash=payload_hash,
        )
        session.add(row)
        try:
            session.flush()
        except IntegrityError:
            # Lost a race with a concurrent delivery of the same event_id.
            session.rollback()
            existing = session.execute(
                select(InboundEvent).where(InboundEvent.event_id == env.event_id)
            ).scalar_one()
        else:
            record_audit(
                session,
                actor="system:ingest",
                action="event.accepted",
                outcome="succeeded",
                correlation_id=env.correlation_id,
                details={
                    "event_id": env.event_id,
                    "event_type": env.event_type.value,
                    "entity_id": env.entity_id,
                    "source": env.source.value,
                },
            )
            session.commit()
            log(
                logger,
                "event accepted",
                correlation_id=env.correlation_id,
                event_id=env.event_id,
                event_type=env.event_type.value,
                entity_id=env.entity_id,
            )
            return IngestOutcome(status="accepted", event_id=env.event_id, correlation_id=env.correlation_id)

    # Same event_id seen before.
    if existing.payload_hash != payload_hash:
        issue = {
            "code": EVENT_ID_CONFLICT,
            "field": "event_id",
            "message": "event_id was already used with different content",
        }
        return _dead_letter(session, raw=raw, raw_bytes=raw_bytes, reason_code=EVENT_ID_CONFLICT, issues=[issue])

    record_audit(
        session,
        actor="system:ingest",
        action="event.duplicate_ignored",
        outcome="ignored",
        correlation_id=env.correlation_id,
        details={"event_id": env.event_id},
    )
    session.commit()
    log(logger, "duplicate event ignored", correlation_id=env.correlation_id, event_id=env.event_id)
    return IngestOutcome(status="duplicate", event_id=env.event_id, correlation_id=env.correlation_id)
