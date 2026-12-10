"""ServiceBusQueue against an in-memory fake that models the broker semantics we rely on:
sessions (one lock holder per bed), scheduled delivery, duplicate detection, delivery counts,
abandon / complete / dead-letter, and lock release on close. Then the REAL worker runs on it."""

from __future__ import annotations

import itertools
import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from careflow_common.domain import CaseState

from app.checkpoint import make_checkpointer
from app.queue import DbInboxQueue
from app.queue.servicebus import ServiceBusQueue
from app.worker import Worker

NEXT = object()
BED, BED2 = "SYN-BED-3A-01", "SYN-BED-3A-02"


@dataclass
class FakeMsg:
    body: bytes
    message_id: str
    session_id: str
    application_properties: dict
    scheduled_enqueue_time_utc: datetime | None = None
    delivery_count: int = 0
    seq: int = 0
    locked: bool = False


def make_msg(body: str, **kw: Any) -> FakeMsg:
    kw.pop("correlation_id", None)
    kw.pop("content_type", None)
    return FakeMsg(body=body.encode(), **kw)


@dataclass
class FakeBroker:
    clock: Any
    max_delivery_count: int = 10
    queue: list[FakeMsg] = field(default_factory=list)
    dlq: list[tuple[FakeMsg, str]] = field(default_factory=list)
    seen_ids: set[str] = field(default_factory=set)
    locked_sessions: set[str] = field(default_factory=set)
    sent: int = 0
    _seq: Any = field(default_factory=lambda: itertools.count(1))

    # client API surface used by ServiceBusQueue
    def get_queue_sender(self, name):
        return _Sender(self)

    def get_queue_receiver(self, name, session_id, max_wait_time):
        assert session_id is NEXT
        return _Receiver(self)

    def available(self, m: FakeMsg) -> bool:
        return not m.locked and (m.scheduled_enqueue_time_utc is None or m.scheduled_enqueue_time_utc <= self.clock.now())


class _Sender:
    def __init__(self, b: FakeBroker):
        self.b = b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def send_messages(self, msgs):
        for m in msgs if isinstance(msgs, list) else [msgs]:
            self.b.sent += 1
            if m.message_id in self.b.seen_ids:  # duplicate detection
                continue
            self.b.seen_ids.add(m.message_id)
            m.seq = next(self.b._seq)
            self.b.queue.append(m)


class _Receiver:
    def __init__(self, b: FakeBroker):
        self.b, self.session, self.inflight = b, None, []

    def receive_messages(self, max_message_count, max_wait_time):
        sessions = [m.session_id for m in sorted(self.b.queue, key=lambda m: m.seq)
                    if self.b.available(m) and m.session_id not in self.b.locked_sessions]
        if not sessions:
            raise type("OperationTimeoutError", (Exception,), {})()
        self.session = sessions[0]
        self.b.locked_sessions.add(self.session)
        # FIFO over *active* messages; scheduled ones stay invisible until their time.
        out = []
        for m in sorted((m for m in self.b.queue if m.session_id == self.session), key=lambda m: m.seq):
            if len(out) == max_message_count:
                break
            if not self.b.available(m):
                continue
            m.locked, m.delivery_count = True, m.delivery_count + 1
            out.append(m)
        self.inflight += out
        return out

    def complete_message(self, m):
        self.b.queue.remove(m)
        self.inflight.remove(m)

    def abandon_message(self, m):
        m.locked = False
        self.inflight.remove(m)
        if m.delivery_count >= self.b.max_delivery_count:
            self.b.queue.remove(m)
            self.b.dlq.append((m, "MaxDeliveryCountExceeded"))

    def dead_letter_message(self, m, reason, error_description):
        self.b.queue.remove(m)
        self.inflight.remove(m)
        self.b.dlq.append((m, reason))

    def close(self):
        for m in self.inflight:
            m.locked = False
        self.inflight.clear()
        self.b.locked_sessions.discard(self.session)


def sb_worker(h, broker=None, **kw):
    broker = broker or FakeBroker(h.clock)
    q = ServiceBusQueue(broker, DbInboxQueue(h.sf, h.clock), h.clock, queue_name="healthflow-events",
                        message_factory=make_msg, next_available_session=NEXT, **kw)
    h.worker = Worker(h.deps, q, make_checkpointer(h.settings))
    return broker, q


def test_happy_path_over_service_bus_with_sessions_per_bed(h):
    broker, _ = sb_worker(h)
    h.discharge(BED)
    h.vacate(BED)
    h.discharge(BED2)
    h.run()
    assert [m for m in broker.queue] == [] and broker.dlq == []
    assert len(h.work_orders(BED)) == 1 and h.case(BED2).stage == "waiting_for_vacancy"
    h.complete(BED)
    h.inspect(BED)
    h.run()
    assert h.case(BED).state == CaseState.VERIFIED and h.bed_status(BED) == "ready"
    assert broker.locked_sessions == set()  # every session lock released after each loop


def test_relay_marks_published_and_duplicates_are_dropped_by_the_broker(h):
    broker, q = sb_worker(h)
    h.discharge(BED)
    assert q.relay() == 1 and q.relay() == 0  # published_at recorded: not re-sent
    with h.sf() as s:  # simulate a second relay instance that crashed before recording
        from app.models import InboundEvent

        s.query(InboundEvent).update({"published_at": None})
        s.commit()
    assert q.relay() == 1
    assert broker.sent == 2 and len(broker.queue) == 1  # duplicate detection (message_id = event_id)
    m = broker.queue[0]
    assert m.session_id == BED and json.loads(m.body)["event_id"] == h.events[-1]["event_id"]


def test_redelivery_of_an_already_handled_event_is_completed_idempotently(h):
    broker, _q = sb_worker(h)
    h.discharge(BED)
    h.run()
    handled = h.events[-1]
    # A stale copy (e.g. lock expired after the DB was updated) arrives again.
    stale = make_msg(json.dumps({"event_id": handled["event_id"], "entity_id": BED}), message_id="copy-1",
                     session_id=BED, application_properties={"inbox_id": 1})
    broker.get_queue_sender("q").send_messages(stale)
    stats = h.worker.run_once()
    assert stats.received == 0 and broker.queue == []
    assert len(h.cases(BED)) == 1


def test_out_of_order_signoff_is_deferred_by_rescheduling_without_delivery_penalty(h):
    broker, _ = sb_worker(h, defer_seconds=10)
    h.discharge(BED)
    h.vacate(BED)
    h.run()
    h.complete(BED, ingest=False)  # cleaning event delayed in transit
    h.inspect(BED)                 # sign-off arrives first
    h.worker.run_once()
    [deferred] = broker.queue
    assert deferred.message_id.startswith(h.events[-1]["event_id"] + "~defer~")
    assert deferred.delivery_count == 0 and deferred.scheduled_enqueue_time_utc > h.clock.now()
    h.ingest(h.events[-2])         # the cleaning event finally arrives
    h.run()
    h.clock.advance(11)
    h.run()
    assert h.case(BED).state == CaseState.VERIFIED and broker.dlq == []


def test_failures_dead_letter_in_db_and_broker(make_harness):
    h = make_harness(worker_max_deliveries=3)
    broker, _ = sb_worker(h)
    h.discharge(BED)
    h.run()
    h.vacate(BED)
    h.faults(beds_outage=True)
    for _ in range(3):
        h.worker.run_once()
    assert [reason for _, reason in broker.dlq] == ["PROCESSING_FAILED"]
    assert h.case(BED).escalation_reason == "PROCESSING_FAILED"


def test_kill_switch_leaves_messages_on_the_broker(h):
    broker, _ = sb_worker(h)
    h.kill_switch(True)
    h.discharge(BED)
    h.vacate(BED)
    h.worker.run_once()
    assert len(broker.queue) == 2 and all(not m.locked for m in broker.queue)  # relayed, not consumed
    h.kill_switch(False)
    h.run()
    assert len(h.work_orders(BED)) == 1 and broker.queue == []


def test_real_sdk_message_accepts_our_fields():
    from datetime import UTC

    from azure.servicebus import ServiceBusMessage

    from app.clock import FakeClock

    q = ServiceBusQueue(object(), None, FakeClock(), queue_name="q", message_factory=ServiceBusMessage,
                        next_available_session=NEXT)
    env = {"event_id": "evt-1", "entity_id": BED, "event_type": "vacancy_confirmed", "correlation_id": "corr-1"}
    m = q._message(env, 7, scheduled_enqueue_time_utc=datetime(2026, 12, 10, tzinfo=UTC))
    assert m.session_id == BED and m.message_id == "evt-1" and m.application_properties["inbox_id"] == 7
    assert json.loads(str(m)) == env
