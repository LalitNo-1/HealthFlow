"""Supervised dead-letter handling: replay (re-queue) or discard, by a named operator with a reason.

Replay is only possible for events the WORKER dead-lettered (they passed validation and sit in
the inbox as IGNORED). Events rejected at ingest are bad input: they can only be discarded and
must be fixed at the source. A replay re-queues the original inbox row, so the agent loop
reconciles it against authoritative state exactly like a first delivery: a replay of something
already handled is ignored as stale, and it can never create a second work order.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from careflow_common.synthetic import find_non_synthetic
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.audit import record_audit
from app.models import DeadLetter, DeadLetterStatus, InboundEvent, InboxStatus


class DeadLetterActionError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def inbox_row(session: Session, dl: DeadLetter) -> InboundEvent | None:
    """The inbox row behind a worker-side dead letter (None for ingest-time rejections)."""
    if not dl.event_id:
        return None
    return session.execute(select(InboundEvent).where(InboundEvent.event_id == dl.event_id)).scalar_one_or_none()


def is_replayable(session: Session, dl: DeadLetter) -> bool:
    row = inbox_row(session, dl)
    return dl.status == DeadLetterStatus.OPEN and row is not None and row.status == InboxStatus.IGNORED


def resolve_dead_letter(
    session: Session, dl_id: int, *, action: Literal["replay", "discard"], actor_staff_id: str, reason: str,
    now: datetime,
) -> DeadLetter:
    reason = reason.strip()
    if len(reason) < 5:
        raise DeadLetterActionError(422, "a reason (at least 5 characters) is required")
    if find_non_synthetic(reason):
        raise DeadLetterActionError(422, "reason looks like it contains real personal data; remove it")
    dl = session.get(DeadLetter, dl_id)
    if dl is None:
        raise DeadLetterActionError(404, "dead letter not found")
    row = inbox_row(session, dl)
    if action == "replay" and not is_replayable(session, dl):
        raise DeadLetterActionError(
            409, "not replayable: only events the worker dead-lettered can be replayed; "
                 "events rejected at ingest must be fixed and re-sent by the source system")

    new_status = DeadLetterStatus.REPLAYED if action == "replay" else DeadLetterStatus.DISCARDED
    # Conditional update: two operators clicking at once cannot both act on the same item.
    n = session.execute(
        update(DeadLetter).where(DeadLetter.id == dl_id, DeadLetter.status == DeadLetterStatus.OPEN)
        .values(status=new_status, resolved_at=now, resolved_by=actor_staff_id, resolution_reason=reason)
    ).rowcount
    if not n:
        session.rollback()
        raise DeadLetterActionError(409, "already handled")

    if action == "replay" and row is not None:
        # Back into the inbox as a fresh delivery; the outbox relay republishes it (Service Bus)
        # under a distinct message id.
        row.status = InboxStatus.ACCEPTED
        row.outcome_reason = None
        row.processed_at = None
        row.published_at = None
        row.delivery_count = 0
        row.replay_count = (row.replay_count or 0) + 1

    # The reason text stays on the dead-letter row; the audit log records only that one exists.
    record_audit(session, actor=f"staff:{actor_staff_id}", action=f"dead_letter.{action}", outcome="ok",
                 correlation_id=dl.correlation_id, now=now,
                 details={"dead_letter_id": dl.id, "event_id": dl.event_id, "reason_code": dl.reason_code,
                          "replay_count": row.replay_count if (action == "replay" and row) else None,
                          "has_reason": True})
    session.commit()
    session.refresh(dl)
    return dl
