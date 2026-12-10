"""LangGraph state for one case (thread_id = case id). Persisted by the checkpointer."""

from __future__ import annotations

from typing import Any, TypedDict

TICK = "_tick"  # synthetic trigger used by the timeout/SLA sweeper


class CaseGraphState(TypedDict, total=False):
    case_id: str
    event: dict[str, Any]  # validated envelope (or {"event_type": "_tick"})
    trigger_id: str
    next: str
    intake_done: bool
    tick_done: bool
    halted: bool
    halt_reason: str | None
    escalation: dict[str, str] | None  # {"reason", "summary"}
    event_outcome: str | None  # e.g. "ignored:STALE_VACANCY"
    trail: list[str]


def initial_state(case_id: str, event: dict[str, Any], trigger_id: str) -> CaseGraphState:
    return CaseGraphState(
        case_id=case_id,
        event=event,
        trigger_id=trigger_id,
        next="",
        intake_done=False,
        tick_done=False,
        halted=False,
        halt_reason=None,
        escalation=None,
        event_outcome=None,
        trail=[],
    )
