"""LangGraph wiring: a deterministic supervisor routes each case through specialists.

    START -> supervisor -> {intake | bed_resource | housekeeping | safety_verifier | escalate} -> supervisor ... -> END

The supervisor's routing is a pure function of the persisted case (state + stage) and the
per-run flags; the LLM never decides control flow. Each node commits its own DB changes and
LangGraph checkpoints after every node (thread_id = case id), so a crash mid-run resumes
from the last completed node. External writes are idempotent, so a replayed node is safe.
"""

from __future__ import annotations

import uuid

from careflow_common.domain import CaseState
from langgraph.graph import END, START, StateGraph

from app.agents.bed_resource import make_bed_resource
from app.agents.deps import Deps
from app.agents.housekeeping import make_housekeeping
from app.agents.intake import make_intake
from app.agents.safety_verifier import make_safety_verifier
from app.agents.state import TICK, CaseGraphState
from app.case_ops import escalate_case
from app.models import Case
from app.state_machine import Stage

RECURSION_LIMIT = 40


def route(case: Case, state: CaseGraphState) -> str:
    if CaseState(case.state).is_terminal:
        return END
    if state.get("escalation"):
        return "escalate"
    if state.get("halted"):
        return END
    if not state.get("intake_done"):
        return "intake"
    stage = Stage(case.stage)
    if stage == Stage.READY_FOR_PLANNING:
        return "bed_resource"
    if stage in (Stage.PLANNED, Stage.CLEANING_REPORTED):
        return "housekeeping"
    if stage in (Stage.SIGNOFF_REPORTED, Stage.INSPECTION_FAILED_REPORTED, Stage.WRITING_READY):
        return "safety_verifier"
    if state["event"].get("event_type") == TICK and not state.get("tick_done"):
        if stage == Stage.WAITING_FOR_CLEANING:
            return "housekeeping"
        if stage == Stage.WAITING_FOR_INSPECTION:
            return "safety_verifier"
    return END


def build_graph(deps: Deps, checkpointer=None):
    def supervisor(state: CaseGraphState) -> CaseGraphState:
        with deps.session_factory() as s:
            case = s.get(Case, uuid.UUID(state["case_id"]))
            nxt = route(case, state)
        return {"next": nxt}

    def escalate(state: CaseGraphState) -> CaseGraphState:
        esc = state["escalation"] or {}
        with deps.session_factory() as s:
            case = s.get(Case, uuid.UUID(state["case_id"]))
            escalate_case(s, case, reason=esc.get("reason", "UNSPECIFIED"),
                          summary=esc.get("summary", ""), actor="agent:supervisor", clock=deps.clock)
            s.commit()
        return {"trail": [*state.get("trail", []), "escalate"]}

    g = StateGraph(CaseGraphState)
    g.add_node("supervisor", supervisor)
    g.add_node("intake", make_intake(deps))
    g.add_node("bed_resource", make_bed_resource(deps))
    g.add_node("housekeeping", make_housekeeping(deps))
    g.add_node("safety_verifier", make_safety_verifier(deps))
    g.add_node("escalate", escalate)
    g.add_edge(START, "supervisor")
    g.add_conditional_edges(
        "supervisor",
        lambda st: st["next"],
        {n: n for n in ("intake", "bed_resource", "housekeeping", "safety_verifier", "escalate")} | {END: END},
    )
    for n in ("intake", "bed_resource", "housekeeping", "safety_verifier", "escalate"):
        g.add_edge(n, "supervisor")
    return g.compile(checkpointer=checkpointer)
