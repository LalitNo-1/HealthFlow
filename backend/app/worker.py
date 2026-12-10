"""Event-driven worker: consumes the queue, runs each case's LangGraph, sweeps timeouts.

    python -m app.worker

Per message:
  kill switch / queue paused -> do nothing (events stay queued, nothing is lost)
  resolve case (reconcile)   -> ignored | held | case
  run graph (thread=case)    -> resumes a crashed run first, then processes this event
  outcome                    -> complete | abandon (halted/deferred) | retry | dead-letter + escalate
"""

from __future__ import annotations

import logging
import signal
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import httpx
from careflow_common.logging import configure_logging, correlation_id_var, log
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.agents import RECURSION_LIMIT, TICK, Deps, build_graph, initial_state
from app.case_ops import escalate_case
from app.checkpoint import make_checkpointer
from app.config import Settings, get_settings
from app.db import get_engine
from app.flags import queue_paused
from app.gateway import INSPECTION_SIGNOFF
from app.hardening import enforce
from app.llm import make_llm
from app.models import Approval, ApprovalStatus, Case, ServiceHeartbeat
from app.queue import DbInboxQueue, EventQueue, QueueMessage
from app.reconcile import resolve_case
from app.state_machine import Stage
from app.telemetry import configure_telemetry
from app.tools import HospitalSystemsClient, PermanentToolError
from app.tools.auth import connector_auth

logger = logging.getLogger("healthflow.worker")


@dataclass
class RunStats:
    paused: bool = False
    received: int = 0
    processed: int = 0
    ignored: int = 0
    deferred: int = 0
    failed: int = 0
    dead_lettered: int = 0
    ticks: int = 0
    outcomes: list[str] = field(default_factory=list)


class Worker:
    def __init__(self, deps: Deps, queue: EventQueue, checkpointer=None) -> None:
        self.deps = deps
        self.queue = queue
        self.graph = build_graph(deps, checkpointer)
        self._last_beat = 0.0

    def heartbeat(self, stats: RunStats, *, force: bool = False) -> None:
        """Record liveness (wall-clock, throttled) for the Control Center's health screen."""
        now = time.monotonic()
        if not force and now - self._last_beat < 5:
            return
        self._last_beat = now
        with self.deps.session_factory() as s:
            beat = s.get(ServiceHeartbeat, "worker") or ServiceHeartbeat(service="worker")
            beat.last_seen_at = datetime.now(UTC)
            beat.details = {"paused": stats.paused, "llm": self.deps.llm.name,
                            "policy_version": self.deps.settings.policy_version}
            s.merge(beat)
            s.commit()

    # --------------------------------------------------------------------- main loop

    def run_once(self) -> RunStats:
        stats = RunStats()
        with self.deps.session_factory() as s:
            if queue_paused(s):
                stats.paused = True
        self.heartbeat(stats)
        relay = getattr(self.queue, "relay", None)
        if relay:  # Service Bus: publish newly accepted inbox rows (outbox relay); safe while paused
            relay()
        if stats.paused:
            return stats
        try:
            for msg in self.queue.receive(self.deps.settings.worker_batch_size):
                stats.received += 1
                self._process(msg, stats)
        finally:
            release = getattr(self.queue, "release", None)
            if release:  # Service Bus: give the bed's session back to the pool
                release()
        stats.ticks = self.sweep()
        return stats

    def run_until_idle(self, max_rounds: int = 20) -> list[RunStats]:
        """Run until a round does nothing (tests / replay)."""
        rounds = []
        for _ in range(max_rounds):
            st = self.run_once()
            rounds.append(st)
            if st.paused or (st.received == st.deferred and st.ticks == 0):
                break
        return rounds

    # --------------------------------------------------------------------- per event

    def _invoke(self, case_id: uuid.UUID, trigger: dict, trigger_id: str) -> dict:
        config = {"configurable": {"thread_id": f"case:{case_id}"}, "recursion_limit": RECURSION_LIMIT}
        snap = self.graph.get_state(config)
        if snap.next:  # a previous run crashed mid-graph: finish it from its checkpoint first
            log(logger, "resuming interrupted graph run", case_id=str(case_id), pending=list(snap.next))
            result = self.graph.invoke(None, config)
            if snap.values.get("trigger_id") == trigger_id:
                return result
        return self.graph.invoke(initial_state(str(case_id), trigger, trigger_id), config)

    def _process(self, msg: QueueMessage, stats: RunStats) -> None:
        env = msg.envelope
        token = correlation_id_var.set(env.get("correlation_id"))
        case_id = None
        try:
            with self.deps.session_factory() as s:
                res = resolve_case(s, self.deps, env)
            if res.case_id is None:
                self.queue.complete(msg, case_id=None, outcome="ignored", reason=res.ignore_reason)
                stats.ignored += 1
                stats.outcomes.append(f"{msg.event_id}:ignored:{res.ignore_reason}")
                log(logger, "event ignored", event_id=msg.event_id, reason=res.ignore_reason)
                return
            case_id = res.case_id
            result = self._invoke(case_id, env, msg.event_id)
            if result.get("halted"):
                # Kill switch or out-of-order deferral: leave the event queued, no delivery penalty.
                self.queue.abandon(msg, count_delivery=False, error=result.get("halt_reason"))
                stats.deferred += 1
                stats.outcomes.append(f"{msg.event_id}:halted:{result.get('halt_reason')}")
                return
            outcome = result.get("event_outcome")
            if outcome and outcome.startswith("ignored:"):
                self.queue.complete(msg, case_id=case_id, outcome="ignored", reason=outcome.split(":", 1)[1])
                stats.ignored += 1
            else:
                self.queue.complete(msg, case_id=case_id)
                stats.processed += 1
            stats.outcomes.append(f"{msg.event_id}:{outcome or 'processed'}:{'>'.join(result.get('trail', []))}")
        except Exception as exc:  # noqa: BLE001 - failure boundary: bounded redelivery, then dead-letter + escalate
            stats.failed += 1
            count = self.queue.abandon(msg, count_delivery=True, error=type(exc).__name__)
            # 4xx / invalid responses won't fix themselves: don't burn the retry budget on them.
            permanent = isinstance(exc, PermanentToolError)
            log(logger, "event processing failed", level=logging.WARNING, event_id=msg.event_id,
                exc_type=type(exc).__name__, delivery_count=count, permanent=permanent)
            if permanent or count >= self.deps.settings.worker_max_deliveries:
                self.queue.dead_letter(msg, reason_code="PROCESSING_FAILED",
                                       detail=f"failed {count} times ({type(exc).__name__})")
                stats.dead_lettered += 1
                if case_id is not None:
                    with self.deps.session_factory() as s:
                        case = s.get(Case, case_id)
                        escalate_case(s, case, reason="PROCESSING_FAILED",
                                      summary=f"Event {msg.event_id} could not be processed ({type(exc).__name__})",
                                      actor="system:worker", clock=self.deps.clock)
                        s.commit()
        finally:
            correlation_id_var.reset(token)

    # --------------------------------------------------------------------- timeouts

    def sweep(self) -> int:
        """Fire a TICK into cases whose inspection approval or housekeeping SLA has expired."""
        now = self.deps.clock.now()
        sla = timedelta(seconds=self.deps.settings.work_order_sla_seconds)
        with self.deps.session_factory() as s:
            due_inspection = s.execute(
                select(Case.id).join(Approval, Approval.case_id == Case.id).where(
                    Case.stage == Stage.WAITING_FOR_INSPECTION.value,
                    Approval.approval_type == INSPECTION_SIGNOFF,
                    Approval.status == ApprovalStatus.PENDING,
                    Approval.due_at <= now,
                )
            ).scalars().all()
            due_sla = s.execute(
                select(Case.id).where(
                    Case.stage == Stage.WAITING_FOR_CLEANING.value,
                    Case.work_order_created_at <= now - sla,
                )
            ).scalars().all()
        ticks = 0
        for case_id in {*due_inspection, *due_sla}:
            tick_id = f"tick-{uuid.uuid4()}"
            try:
                self._invoke(case_id, {"event_type": TICK}, tick_id)
                ticks += 1
            except Exception as exc:  # noqa: BLE001 - one bad case must not stop the sweep
                log(logger, "tick failed", level=logging.WARNING, case_id=str(case_id), exc_type=type(exc).__name__)
        return ticks


def build_worker(settings: Settings | None = None) -> Worker:
    settings = settings or get_settings()
    sf = sessionmaker(bind=get_engine(), expire_on_commit=False)
    http = httpx.Client(timeout=settings.http_timeout_seconds, auth=connector_auth(settings))
    tools = HospitalSystemsClient(http, settings.mock_base_url, max_attempts=settings.max_write_attempts,
                                  backoff_seconds=settings.retry_backoff_seconds)
    deps = Deps.build(sf, tools, make_llm(settings), settings)
    queue: EventQueue = DbInboxQueue(sf, deps.clock)
    if settings.queue_backend == "servicebus":
        from app.queue.servicebus import build_servicebus_queue

        queue = build_servicebus_queue(settings, queue, deps.clock)
    return Worker(deps, queue, make_checkpointer(settings))


def main() -> None:  # pragma: no cover - process entrypoint
    settings = get_settings()
    configure_logging("healthflow-worker", settings.log_level)
    enforce(settings)
    configure_telemetry(settings, "healthflow-worker")
    worker = build_worker(settings)
    stop = {"flag": False}
    signal.signal(signal.SIGTERM, lambda *_: stop.update(flag=True))
    signal.signal(signal.SIGINT, lambda *_: stop.update(flag=True))
    log(logger, "worker started", llm=worker.deps.llm.name, policy_version=settings.policy_version)
    while not stop["flag"]:
        try:
            stats = worker.run_once()
            if stats.received or stats.ticks:
                log(logger, "worker round", received=stats.received, processed=stats.processed,
                    ignored=stats.ignored, deferred=stats.deferred, failed=stats.failed, ticks=stats.ticks)
        except Exception as exc:  # noqa: BLE001 - keep the worker loop alive
            log(logger, "worker round crashed", level=logging.ERROR, exc_type=type(exc).__name__)
        time.sleep(settings.worker_poll_seconds)
    log(logger, "worker stopped")


if __name__ == "__main__":  # pragma: no cover
    main()
