"""Restart survival (LangGraph checkpoints), poison messages, connector outages, queue impls."""

from careflow_common.domain import CaseState
from sqlalchemy import select

from app.models import DeadLetter
from app.queue import InMemoryQueue

BED = "SYN-BED-3A-01"


def test_crash_mid_graph_resumes_from_checkpoint_after_restart_without_duplicate_write(h):
    real = h.deps.gateway.create_work_order
    calls = {"n": 0}

    def crash_after_write(*a, **kw):
        calls["n"] += 1
        wo = real(*a, **kw)  # the external side effect HAS happened...
        if calls["n"] == 1:
            raise RuntimeError("process killed")  # ...but the node never finished
        return wo

    h.deps.gateway.create_work_order = crash_after_write
    h.discharge(BED)
    h.vacate(BED)
    h.worker.run_once()
    case = h.case(BED)
    assert case.work_order_id is None and len(h.work_orders(BED)) == 1
    config = {"configurable": {"thread_id": f"case:{case.id}"}}
    assert h.worker.graph.get_state(config).next == ("housekeeping",)

    h.worker = h.new_worker()  # "restart": new graph + new checkpointer connection, same DB
    assert h.worker.graph.get_state(config).next == ("housekeeping",)
    h.run()
    case = h.case(BED)
    assert case.state == CaseState.EXECUTING and case.work_order_id is not None
    assert len(h.work_orders(BED)) == 1  # receipt replayed, no second work order
    [r] = h.receipts(case, "create_work_order")
    assert r.status.value == "succeeded"


def test_connector_outage_retries_then_dead_letters_and_escalates(make_harness):
    h = make_harness(worker_max_deliveries=3)
    h.discharge(BED)
    h.run()
    ev = h.vacate(BED)
    h.faults(beds_outage=True)  # Bed Management goes down before the worker sees the vacancy
    for _ in range(3):
        h.worker.run_once()
    row = h.inbox(ev["event_id"])
    assert row.status.value == "ignored" and row.outcome_reason == "PROCESSING_FAILED"
    case = h.case(BED)
    assert case.state == CaseState.ESCALATED and case.escalation_reason == "PROCESSING_FAILED"
    with h.sf() as s:
        assert s.execute(select(DeadLetter.reason_code)).scalars().all() == ["PROCESSING_FAILED"]
    assert h.work_orders(BED) == []


def test_transient_outage_recovers_within_delivery_budget(make_harness):
    h = make_harness(worker_max_deliveries=5)
    h.discharge(BED)
    h.run()
    h.vacate(BED)
    h.faults(beds_outage=True)
    h.worker.run_once()
    assert h.work_orders(BED) == []
    h.faults()
    h.run()
    assert len(h.work_orders(BED)) == 1


def test_in_memory_queue_semantics():
    q = InMemoryQueue()
    q.send({"event_id": "evt-1"})
    [m] = q.receive(10)
    assert q.abandon(m, count_delivery=True) == 1
    [m] = q.receive(10)
    q.dead_letter(m, reason_code="X", detail="y")
    assert q.receive(10) == [] and q.dead[0][1] == "X"


def test_permanent_tool_error_is_not_retried(make_harness):
    h = make_harness(worker_max_deliveries=5)
    h.discharge(BED)
    h.vacate(BED)
    h.run()
    h.complete(BED)
    # Housekeeping "loses" the work order: GET returns 404 (permanent), not a transient 5xx.
    from mock_systems.state import STATE

    STATE.work_orders.clear()
    ev = h.events[-1]
    h.worker.run_once()
    row = h.inbox(ev["event_id"])
    assert row.delivery_count == 1 and row.outcome_reason == "PROCESSING_FAILED"
    assert h.case(BED).escalation_reason == "PROCESSING_FAILED"


def test_unknown_encounter_is_ignored_not_retried(h):
    from careflow_common.events import EventType, build_event

    h.vacate(BED)
    h.run()
    ev = build_event(EventType.DISCHARGE_CONFIRMED,
                     {"bed_id": BED, "encounter_id": "SYN-ENC-99999999", "ward": "SYN-WARD-3A"},
                     occurred_at=h.clock.now())
    h.ingest(ev)
    h.run()
    row = h.inbox(ev["event_id"])
    assert row.outcome_reason in ("EHR_UNKNOWN_ENCOUNTER", "ENCOUNTER_MISMATCH") and row.delivery_count == 0
