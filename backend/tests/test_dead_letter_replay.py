"""Supervised dead-letter replay / discard."""

from careflow_common.domain import CaseState
from sqlalchemy import select

from app.models import AuditLog
from tests.conftest import BED_MANAGER, HK_SUPERVISOR, OPS_ADMIN, VIEWER

BED = "SYN-BED-3A-01"


def outage_dead_letter(make_harness):
    """Bed Management is down long enough that the worker dead-letters the vacancy."""
    h = make_harness(worker_max_deliveries=2)
    h.discharge(BED)
    h.run()
    ev = h.vacate(BED)
    h.faults(beds_outage=True)
    for _ in range(2):
        h.worker.run_once()
    assert h.inbox(ev["event_id"]).status.value == "ignored"
    h.faults()
    return h, ev


def dl_for(client, headers, event_id):
    return next(d for d in client.get("/dead-letters", headers=headers).json() if d["event_id"] == event_id)


def test_worker_dead_letter_is_replayable_and_replay_requeues_once(client, login, make_harness):
    h, ev = outage_dead_letter(make_harness)
    mgr = login(BED_MANAGER)
    dl = dl_for(client, mgr, ev["event_id"])
    assert dl["stage"] == "worker" and dl["replayable"] is True and dl["reason_code"] == "PROCESSING_FAILED"

    r = client.post(f"/dead-letters/{dl['id']}/replay", headers=mgr, json={"reason": "bed API restored after outage"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "replayed" and out["resolved_by"] == BED_MANAGER and out["replayable"] is False
    row = h.inbox(ev["event_id"])
    assert row.status.value == "accepted" and row.replay_count == 1 and row.delivery_count == 0

    # Second click / second operator: refused, nothing re-queued twice.
    again = client.post(f"/dead-letters/{dl['id']}/replay", headers=login(OPS_ADMIN), json={"reason": "retry again"})
    assert again.status_code == 409
    assert h.inbox(ev["event_id"]).replay_count == 1

    h.run()
    # Whatever the case outcome, the replay never produces more than one work order.
    assert len(h.work_orders(BED)) <= 1
    with h.sf() as s:
        entry = s.execute(select(AuditLog).where(AuditLog.action == "dead_letter.replay")).scalar_one()
    assert entry.actor == f"staff:{BED_MANAGER}" and entry.details["has_reason"] is True
    assert "restored" not in str(entry.details)  # reason text is not copied into the audit log


def test_ingest_rejections_can_be_discarded_but_not_replayed(client, login):
    from tests.test_ingest import vacancy

    client.post("/events", json=vacancy(schema_version="9.9"))
    mgr = login(BED_MANAGER)
    [dl] = client.get("/dead-letters", headers=mgr).json()
    r = client.post(f"/dead-letters/{dl['id']}/replay", headers=mgr, json={"reason": "try it again please"})
    assert r.status_code == 409 and "source system" in r.json()["detail"]
    r = client.post(f"/dead-letters/{dl['id']}/discard", headers=mgr, json={"reason": "bad schema version from vendor"})
    assert r.status_code == 200 and r.json()["status"] == "discarded"
    assert client.get("/dead-letters", headers=mgr, params={"status": "open"}).json() == []


def test_only_control_roles_with_a_clean_reason_may_act(client, login, make_harness):
    _, ev = outage_dead_letter(make_harness)
    dl = dl_for(client, login(VIEWER), ev["event_id"])
    for who in (VIEWER, HK_SUPERVISOR):
        assert client.post(f"/dead-letters/{dl['id']}/replay", headers=login(who),
                           json={"reason": "restored after outage"}).status_code == 403
    mgr = login(BED_MANAGER)
    assert client.post(f"/dead-letters/{dl['id']}/replay", headers=mgr, json={"reason": "ok"}).status_code == 422
    r = client.post(f"/dead-letters/{dl['id']}/replay", headers=mgr,
                    json={"reason": "called patient on 555-123-4567"})
    assert r.status_code == 422 and "personal data" in r.json()["detail"]
    assert client.post("/dead-letters/99999/replay", headers=mgr, json={"reason": "restored ok"}).status_code == 404


def test_replay_never_takes_an_escalated_turnover_back_from_staff(client, login, make_harness):
    """The outage escalated the case, so staff own that bed now. A replay is processed like any
    delivery and reconciled against that: it is held for staff, and the operator sees why."""
    h, ev = outage_dead_letter(make_harness)
    mgr = login(BED_MANAGER)
    dl = dl_for(client, mgr, ev["event_id"])
    assert h.case(BED).state == CaseState.ESCALATED
    client.post(f"/dead-letters/{dl['id']}/replay", headers=mgr, json={"reason": "bed API restored after outage"})
    h.run()
    assert [(c.state, c.escalation_reason) for c in h.cases(BED)] == [(CaseState.ESCALATED, "PROCESSING_FAILED")]
    assert h.work_orders(BED) == [] and h.ready_writes(BED) == []
    out = dl_for(client, mgr, ev["event_id"])
    assert out["replay_outcome"] == {"inbox_status": "ignored", "reason": "BED_HELD_FOR_STAFF", "replay_count": 1}
