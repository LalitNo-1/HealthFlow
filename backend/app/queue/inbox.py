"""Postgres/SQLite-backed queue over the `inbound_events` inbox table."""

from __future__ import annotations

import uuid
from typing import Any

from careflow_common.ids import canonical_hash
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.audit import record_audit
from app.clock import Clock, as_utc
from app.models import DeadLetter, InboundEvent, InboxStatus
from app.queue.base import QueueMessage


def _envelope(row: InboundEvent) -> dict[str, Any]:
    occurred = as_utc(row.occurred_at)
    return {
        "event_id": row.event_id,
        "source": row.source,
        "event_type": row.event_type,
        "entity_id": row.entity_id,
        "occurred_at": occurred.isoformat(),
        "schema_version": row.schema_version,
        "correlation_id": row.correlation_id,
        "payload": row.payload,
    }


class DbInboxQueue:
    def __init__(self, session_factory: sessionmaker[Session], clock: Clock) -> None:
        self.sf = session_factory
        self.clock = clock

    def send(self, envelope: dict[str, Any]) -> None:
        """No-op: ingest already persisted the event in the inbox (transactional inbox pattern)."""

    def receive(self, max_messages: int) -> list[QueueMessage]:
        with self.sf() as s:
            q = (
                select(InboundEvent)
                .where(InboundEvent.status == InboxStatus.ACCEPTED)
                .order_by(InboundEvent.id)
                .limit(max_messages)
            )
            if s.get_bind().dialect.name == "postgresql":
                q = q.with_for_update(skip_locked=True)
            rows = s.execute(q).scalars().all()
            return [QueueMessage(str(r.id), r.event_id, _envelope(r), r.delivery_count) for r in rows]

    def complete(self, msg: QueueMessage, *, case_id: uuid.UUID | None, outcome: str = "processed",
                 reason: str | None = None) -> None:
        with self.sf() as s:
            row = s.get(InboundEvent, int(msg.message_id))
            row.status = InboxStatus.IGNORED if outcome == "ignored" else InboxStatus.PROCESSED
            row.case_id = case_id
            row.processed_at = self.clock.now()
            row.outcome_reason = reason
            s.commit()

    def abandon(self, msg: QueueMessage, *, count_delivery: bool, error: str | None = None) -> int:
        with self.sf() as s:
            row = s.get(InboundEvent, int(msg.message_id))
            if count_delivery:
                row.delivery_count += 1
            if error:
                row.outcome_reason = error[:64]
            s.commit()
            return row.delivery_count

    def dead_letter(self, msg: QueueMessage, *, reason_code: str, detail: str) -> None:
        with self.sf() as s:
            row = s.get(InboundEvent, int(msg.message_id))
            row.status = InboxStatus.IGNORED
            row.outcome_reason = reason_code
            row.processed_at = self.clock.now()
            dl = DeadLetter(
                event_id=row.event_id, correlation_id=row.correlation_id, source=row.source,
                event_type=row.event_type, reason_code=reason_code,
                issues=[{"code": reason_code, "field": None, "message": detail[:200]}],
                raw_body=msg.envelope, raw_hash=canonical_hash(msg.envelope),
            )
            s.add(dl)
            s.flush()
            record_audit(s, actor="system:worker", action="event.dead_lettered", outcome="rejected",
                         correlation_id=row.correlation_id, now=self.clock.now(),
                         details={"event_id": row.event_id, "reason_code": reason_code, "dead_letter_id": dl.id})
            s.commit()
