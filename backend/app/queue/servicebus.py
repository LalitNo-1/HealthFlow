"""Azure Service Bus transport (queue_backend="servicebus").

The database inbox remains the system of record: ingest validates and stores every event
(dedupe by event_id, audit, KPIs), exactly as locally. Service Bus is the *delivery* layer that
lets several workers scale out safely:

* Outbox relay (`relay()`, run by every worker each loop): publishes ACCEPTED inbox rows that
  have not been published yet. message_id = event_id, so the queue's duplicate detection drops
  re-sends from concurrent relays; the DB `published_at` marks progress.
* Sessions: session_id = bed id. A session is locked to one worker at a time, so events for the
  same bed are processed in order and never concurrently; different beds run in parallel.
* Idempotent consumer: a received message whose inbox row is no longer ACCEPTED (already handled
  before a lock was lost or a relay re-sent it) is simply completed.
* Settlement: complete / dead-letter update the DB first, then settle the broker message.
  Redelivery after a crash between the two is harmless (idempotent consumer above).
* No-penalty deferral (kill switch mid-flight, sign-off before cleaning): the message is
  re-scheduled `servicebus_defer_seconds` later and the original completed, so deferrals never
  consume the broker's MaxDeliveryCount. Real failures use abandon (counted) and, at the worker's
  limit, dead-letter in both the DB and the broker's DLQ.

Auth: DefaultAzureCredential (the worker's user-assigned managed identity holds
"Azure Service Bus Data Owner" on this queue only). No connection strings.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from sqlalchemy import select

from app.clock import Clock
from app.models import InboundEvent, InboxStatus
from app.queue.base import QueueMessage
from app.queue.inbox import DbInboxQueue, _envelope

INBOX_ID_PROP = "inbox_id"


def _prop(msg: Any, key: str) -> Any:
    props = msg.application_properties or {}
    return props.get(key, props.get(key.encode()))


def _body(msg: Any) -> dict[str, Any]:
    body = msg.body
    raw = body if isinstance(body, bytes | str) else b"".join(body)
    return json.loads(raw)


class ServiceBusQueue:
    def __init__(
        self,
        client: Any,
        inbox: DbInboxQueue,
        clock: Clock,
        *,
        queue_name: str,
        max_wait_seconds: float = 2.0,
        defer_seconds: int = 10,
        message_factory: Callable[..., Any] | None = None,
        next_available_session: Any = None,
    ) -> None:
        self.client = client
        self.inbox = inbox
        self.clock = clock
        self.queue_name = queue_name
        self.max_wait = max_wait_seconds
        self.defer_seconds = defer_seconds
        if message_factory is None or next_available_session is None:
            from azure.servicebus import NEXT_AVAILABLE_SESSION, ServiceBusMessage

            message_factory = message_factory or ServiceBusMessage
            next_available_session = next_available_session or NEXT_AVAILABLE_SESSION
        self._make_message = message_factory
        self._next_session = next_available_session
        self._receiver: Any = None
        self._handles: dict[str, Any] = {}  # QueueMessage.message_id -> broker message
        # Counted abandons are settled lazily: the worker may still dead-letter the message in
        # the same pass (abandon -> limit reached -> dead_letter).
        self._pending_abandon: dict[str, Any] = {}

    # --- publishing (outbox relay) -------------------------------------------------------

    def _message(self, env: dict[str, Any], inbox_id: int, *, message_id: str | None = None, **kw: Any) -> Any:
        return self._make_message(
            json.dumps(env, separators=(",", ":")), message_id=message_id or env["event_id"],
            session_id=env["entity_id"],
            correlation_id=env.get("correlation_id"), content_type="application/json",
            application_properties={INBOX_ID_PROP: inbox_id, "event_type": env["event_type"]}, **kw,
        )

    def send(self, envelope: dict[str, Any]) -> None:
        """Ingest already stored the event; the relay publishes it. Kept for interface parity."""

    def relay(self, batch: int = 100) -> int:
        with self.inbox.sf() as s:
            q = (select(InboundEvent)
                 .where(InboundEvent.status == InboxStatus.ACCEPTED, InboundEvent.published_at.is_(None))
                 .order_by(InboundEvent.id).limit(batch))
            if s.get_bind().dialect.name == "postgresql":
                q = q.with_for_update(skip_locked=True)
            rows = s.execute(q).scalars().all()
            if not rows:
                return 0
            with self.client.get_queue_sender(self.queue_name) as sender:
                # A supervised replay gets its own message id, or duplicate detection would drop it.
                sender.send_messages([
                    self._message(_envelope(r), r.id,
                                  message_id=f"{r.event_id}~replay~{r.replay_count}" if r.replay_count else None)
                    for r in rows])
            now = self.clock.now()
            for r in rows:
                r.published_at = now
            s.commit()
            return len(rows)

    # --- consuming -------------------------------------------------------------------------

    def receive(self, max_messages: int) -> list[QueueMessage]:
        self.release()
        self._receiver = self.client.get_queue_receiver(
            self.queue_name, session_id=self._next_session, max_wait_time=self.max_wait)
        try:
            msgs = self._receiver.receive_messages(max_message_count=max_messages, max_wait_time=self.max_wait)
        except Exception as exc:
            if type(exc).__name__ in ("OperationTimeoutError", "SessionCannotBeLockedError"):
                self.release()
                return []
            raise
        out: list[QueueMessage] = []
        with self.inbox.sf() as s:
            for m in msgs:
                inbox_id = _prop(m, INBOX_ID_PROP)
                row = s.get(InboundEvent, int(inbox_id)) if inbox_id is not None else None
                if row is None or row.status != InboxStatus.ACCEPTED:
                    self._receiver.complete_message(m)  # already handled (or unknown): idempotent
                    continue
                qm = QueueMessage(str(row.id), row.event_id, _body(m), row.delivery_count)
                self._handles[qm.message_id] = m
                out.append(qm)
        return out

    def release(self) -> None:
        """Settle pending abandons, then close the session receiver (frees the bed's session)."""
        if self._receiver is not None:
            try:
                for handle in self._pending_abandon.values():
                    self._receiver.abandon_message(handle)
                self._receiver.close()
            finally:
                self._receiver = None
                self._handles.clear()
                self._pending_abandon.clear()

    def complete(self, msg: QueueMessage, *, case_id: uuid.UUID | None, outcome: str = "processed",
                 reason: str | None = None) -> None:
        self.inbox.complete(msg, case_id=case_id, outcome=outcome, reason=reason)
        self._receiver.complete_message(self._handles.pop(msg.message_id))

    def abandon(self, msg: QueueMessage, *, count_delivery: bool, error: str | None = None) -> int:
        count = self.inbox.abandon(msg, count_delivery=count_delivery, error=error)
        handle = self._handles.pop(msg.message_id)
        if count_delivery:
            self._pending_abandon[msg.message_id] = handle
        else:
            # Deferral: schedule a fresh copy later, then complete this one (no delivery penalty).
            at = self.clock.now() + timedelta(seconds=self.defer_seconds)
            with self.client.get_queue_sender(self.queue_name) as sender:
                # A distinct message_id: the original id would be dropped by duplicate detection.
                sender.send_messages(self._message(
                    msg.envelope, int(msg.message_id), message_id=f"{msg.event_id}~defer~{uuid.uuid4().hex[:8]}",
                    scheduled_enqueue_time_utc=at))
            self._receiver.complete_message(handle)
        return count

    def dead_letter(self, msg: QueueMessage, *, reason_code: str, detail: str) -> None:
        self.inbox.dead_letter(msg, reason_code=reason_code, detail=detail)
        handle = self._pending_abandon.pop(msg.message_id, None) or self._handles.pop(msg.message_id)
        self._receiver.dead_letter_message(handle, reason=reason_code, error_description=detail[:200])


def build_servicebus_queue(settings: Any, inbox: DbInboxQueue, clock: Clock) -> ServiceBusQueue:  # pragma: no cover
    """Production wiring: managed identity via DefaultAzureCredential."""
    from azure.identity import DefaultAzureCredential
    from azure.servicebus import ServiceBusClient

    client = ServiceBusClient(settings.servicebus_fully_qualified_namespace, DefaultAzureCredential())
    return ServiceBusQueue(client, inbox, clock, queue_name=settings.servicebus_queue_name,
                           max_wait_seconds=settings.servicebus_max_wait_seconds,
                           defer_seconds=settings.servicebus_defer_seconds)
