"""Control Center operational views: approvals, KPIs, connector health, dead letters, demo replay."""

from __future__ import annotations

import statistics
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

import httpx
from careflow_common.domain import CaseState
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import CONTROL_ROLES, CurrentUser, User, require_roles
from app.clock import as_utc
from app.config import get_settings
from app.db import get_session
from app.dead_letters import DeadLetterActionError, inbox_row, is_replayable, resolve_dead_letter
from app.gateway import INSPECTION_SIGNOFF
from app.models import (
    ActionReceipt,
    Approval,
    ApprovalStatus,
    Case,
    DeadLetter,
    DeadLetterStatus,
    ExceptionItem,
    ExceptionStatus,
    InboundEvent,
    InboxStatus,
    ReceiptStatus,
    ServiceHeartbeat,
    Verification,
    VerificationResult,
)

router = APIRouter(tags=["operations"])
SessionDep = Annotated[Session, Depends(get_session)]


def get_mock_http() -> Iterator[httpx.Client]:
    """HTTP client for the (mock) hospital systems. Tests override this dependency."""
    s = get_settings()
    with httpx.Client(base_url=s.mock_base_url, timeout=s.http_timeout_seconds) as c:
        yield c


MockHttp = Annotated[httpx.Client, Depends(get_mock_http)]


def _iso(dt):
    # Always explicit UTC (SQLite hands back naive datetimes), so browsers don't guess a zone.
    return as_utc(dt).isoformat() if dt else None


# --- approvals ----------------------------------------------------------------------------

@router.get("/approvals")
def list_approvals(session: SessionDep, _: CurrentUser, status: ApprovalStatus | None = ApprovalStatus.PENDING) -> list[dict]:
    """Inspection approvals the automation is waiting on. Read-only by design: a sign-off is
    only accepted from the Staff Portal (authoritative source), never from this UI."""
    q = (select(Approval, Case).join(Case, Case.id == Approval.case_id)
         .order_by(Approval.due_at.asc().nulls_last(), Approval.requested_at).limit(500))
    if status:
        q = q.where(Approval.status == status)
    now = datetime.now(UTC)
    out = []
    for a, c in session.execute(q).all():
        due = as_utc(a.due_at) if a.due_at else None
        out.append({
            "id": str(a.id), "case_id": str(c.id), "bed_id": c.bed_id, "ward": c.ward, "type": a.approval_type,
            "status": a.status.value, "requested_at": _iso(a.requested_at), "due_at": _iso(a.due_at),
            "seconds_remaining": int((due - now).total_seconds()) if due else None,
            "decided_at": _iso(a.decided_at), "decided_by": a.decided_by, "evidence_ref": a.evidence_ref,
            "work_order_id": c.work_order_id, "cleaning_category": c.cleaning_category,
            "case_state": c.state.value, "case_stage": c.stage,
        })
    return out


# --- KPIs -----------------------------------------------------------------------------------

def _minutes(a, b) -> float | None:
    if a is None or b is None:
        return None
    return (as_utc(b) - as_utc(a)).total_seconds() / 60


def _median(xs: list[float | None]) -> float | None:
    vals = [x for x in xs if x is not None and x >= 0]
    return round(statistics.median(vals), 1) if vals else None


@router.get("/kpis")
def kpis(session: SessionDep, _: CurrentUser, window_hours: int | None = None) -> dict[str, Any]:
    q = select(Case)
    if window_hours:
        q = q.where(Case.created_at >= datetime.now(UTC) - timedelta(hours=window_hours))
    cases = list(session.execute(q.order_by(Case.created_at.desc()).limit(5000)).scalars())
    ids = [c.id for c in cases]
    verified = [c for c in cases if c.state == CaseState.VERIFIED]
    sla_min = get_settings().work_order_sla_seconds / 60

    cleaned = [c for c in cases if c.work_order_created_at and c.cleaned_at]
    within_sla = [c for c in cleaned if (_minutes(c.work_order_created_at, c.cleaned_at) or 0) <= sla_min]

    # Zero-false-ready invariant, measured: a successful ready write whose case has no APPROVED
    # inspection-signoff approval. Must always be 0.
    ready_ok = set(session.execute(select(ActionReceipt.case_id).where(
        ActionReceipt.action == "set_bed_ready", ActionReceipt.status == ReceiptStatus.SUCCEEDED,
        ActionReceipt.case_id.in_(ids))).scalars()) if ids else set()
    approved = set(session.execute(select(Approval.case_id).where(
        Approval.approval_type == INSPECTION_SIGNOFF, Approval.status == ApprovalStatus.APPROVED,
        Approval.case_id.in_(ids))).scalars()) if ids else set()

    verifs = Counter(session.execute(select(Verification.result).where(Verification.case_id.in_(ids))).scalars()) if ids else Counter()
    total_verifs = sum(verifs.values())

    return {
        "window_hours": window_hours,
        "generated_at": datetime.now(UTC).isoformat(),
        "cases_total": len(cases),
        "cases_by_state": dict(Counter(c.state.value for c in cases)),
        "escalations_by_reason": dict(Counter(c.escalation_reason for c in cases if c.escalation_reason)),
        "verified_turnovers": len(verified),
        "median_minutes": {
            "vacancy_to_ready": _median([_minutes(c.vacancy_at, c.ready_at) for c in verified]),
            "discharge_to_ready": _median([_minutes(c.discharge_at, c.ready_at) for c in verified]),
            "vacancy_to_work_order": _median([_minutes(c.vacancy_at, c.work_order_created_at) for c in cases]),
            "work_order_to_cleaned": _median([_minutes(c.work_order_created_at, c.cleaned_at) for c in cases]),
            "cleaned_to_signoff": _median([_minutes(c.cleaned_at, c.signed_off_at) for c in cases]),
        },
        "housekeeping_sla": {
            "sla_minutes": sla_min, "completed": len(cleaned), "within_sla": len(within_sla),
            "compliance_pct": round(100 * len(within_sla) / len(cleaned), 1) if cleaned else None,
        },
        "bed_state_consistency": {
            "readback_checks": total_verifs,
            "readback_match": verifs.get(VerificationResult.MATCH, 0),
            "readback_mismatch": verifs.get(VerificationResult.MISMATCH, 0),
            "match_pct": round(100 * verifs.get(VerificationResult.MATCH, 0) / total_verifs, 1) if total_verifs else None,
        },
        "false_ready_updates": len(ready_ok - approved),
        "open_exceptions": session.scalar(select(func.count()).select_from(ExceptionItem).where(
            ExceptionItem.status != ExceptionStatus.RESOLVED)) or 0,
    }


# --- connector / service health ---------------------------------------------------------------

@router.get("/connectors")
def connectors(session: SessionDep, _: CurrentUser, mock: MockHttp) -> dict[str, Any]:
    now = datetime.now(UTC)
    try:
        r = mock.get("/health")
        r.raise_for_status()
        systems = r.json().get("connectors", {})
        reachable = True
    except (httpx.HTTPError, ValueError):
        systems, reachable = {}, False
    names = ("sandbox_ehr", "bed_management", "housekeeping", "staff_portal", "resources")
    beat = session.get(ServiceHeartbeat, "worker")
    beat_age = (now - as_utc(beat.last_seen_at)).total_seconds() if beat else None
    oldest = session.scalar(select(func.min(InboundEvent.received_at)).where(InboundEvent.status == InboxStatus.ACCEPTED))
    return {
        "checked_at": now.isoformat(),
        "hospital_systems_reachable": reachable,
        "connectors": [{"name": n, "status": systems.get(n, "unknown") if reachable else "unreachable"} for n in names],
        "worker": {
            "status": "down" if beat_age is None or beat_age > 30 else ("paused" if (beat.details or {}).get("paused") else "up"),
            "last_seen_at": _iso(beat.last_seen_at) if beat else None,
            "seconds_since_heartbeat": round(beat_age, 1) if beat_age is not None else None,
            "details": beat.details if beat else None,
        },
        "queue": {
            "pending": session.scalar(select(func.count()).select_from(InboundEvent).where(
                InboundEvent.status == InboxStatus.ACCEPTED)) or 0,
            "oldest_pending_age_seconds": round((now - as_utc(oldest)).total_seconds(), 1) if oldest else None,
            "dead_letters": session.scalar(select(func.count()).select_from(DeadLetter)) or 0,
        },
    }


# --- demo replay (local demos only) -------------------------------------------------------------

def _require_demo() -> None:
    if not get_settings().demo_mode:
        raise HTTPException(404, "demo mode is off")


def _proxy(resp: httpx.Response) -> Any:
    if resp.status_code >= 400:
        raise HTTPException(resp.status_code if resp.status_code < 500 else 502, resp.text[:300])
    return resp.json()


@router.get("/demo/scenarios", dependencies=[Depends(_require_demo)])
def demo_scenarios(_: CurrentUser, mock: MockHttp) -> Any:
    return _proxy(mock.get("/admin/scenarios"))


@router.post("/demo/scenarios/{name}/run", dependencies=[Depends(_require_demo)])
def demo_run(name: str, user: Annotated[User, Depends(require_roles(*CONTROL_ROLES))], mock: MockHttp) -> Any:
    return _proxy(mock.post(f"/admin/scenarios/{name}/run", json={"requested_by": user.staff_id}))


@router.get("/demo/runs/{run_id}", dependencies=[Depends(_require_demo)])
def demo_run_status(run_id: str, _: CurrentUser, mock: MockHttp) -> Any:
    return _proxy(mock.get(f"/admin/scenarios/runs/{run_id}"))


# --- dead letters (supervised review, replay, discard) -----------------------------------------

class DeadLetterAction(BaseModel):
    reason: str = Field(min_length=5, max_length=200)


def _dead_letter_out(session: Session, d: DeadLetter) -> dict[str, Any]:
    # Never returns the raw body: operators see codes and issues, not payloads.
    row = inbox_row(session, d)
    replay = None
    if row is not None and row.replay_count:
        # What happened to the replayed delivery (accepted = still queued).
        replay = {"inbox_status": row.status.value, "reason": row.outcome_reason, "replay_count": row.replay_count}
    return {
        "id": d.id, "event_id": d.event_id, "correlation_id": d.correlation_id, "source": d.source,
        "event_type": d.event_type, "reason_code": d.reason_code, "issues": d.issues, "status": d.status.value,
        "received_at": as_utc(d.received_at).isoformat() if d.received_at else None,
        "raw_retained": d.raw_body is not None,
        "stage": "worker" if row is not None else "ingest",
        "replayable": is_replayable(session, d),
        "resolved_at": as_utc(d.resolved_at).isoformat() if d.resolved_at else None,
        "resolved_by": d.resolved_by, "resolution_reason": d.resolution_reason,
        "replay_outcome": replay,
    }


@router.get("/dead-letters")
def list_dead_letters(session: SessionDep, _: CurrentUser, status: DeadLetterStatus | None = None,
                      limit: int = 100) -> list[dict[str, Any]]:
    q = select(DeadLetter).order_by(DeadLetter.id.desc()).limit(min(limit, 500))
    if status:
        q = q.where(DeadLetter.status == status)
    return [_dead_letter_out(session, d) for d in session.execute(q).scalars()]


def _act(dl_id: int, action: str, body: DeadLetterAction, session: Session, user: User) -> dict[str, Any]:
    try:
        d = resolve_dead_letter(session, dl_id, action=action, actor_staff_id=user.staff_id, reason=body.reason,
                                now=datetime.now(UTC))
    except DeadLetterActionError as exc:
        raise HTTPException(exc.status_code, exc.detail) from None
    return _dead_letter_out(session, d)


@router.post("/dead-letters/{dl_id}/replay")
def replay_dead_letter(dl_id: int, body: DeadLetterAction, session: SessionDep,
                       user: Annotated[User, Depends(require_roles(*CONTROL_ROLES))]) -> dict[str, Any]:
    return _act(dl_id, "replay", body, session, user)


@router.post("/dead-letters/{dl_id}/discard")
def discard_dead_letter(dl_id: int, body: DeadLetterAction, session: SessionDep,
                        user: Annotated[User, Depends(require_roles(*CONTROL_ROLES))]) -> dict[str, Any]:
    return _act(dl_id, "discard", body, session, user)
