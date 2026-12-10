import re

from careflow_common.domain import BED_ID_PATTERN, ENCOUNTER_ID_PATTERN, STAFF_ID_PATTERN
from careflow_common.events import validate_event
from mock_systems.seed import build_seed

BED = "SYN-BED-3A-01"
WO_BODY = {"bed_id": BED, "cleaning_category": "discharge_terminal", "requested_by": "agent:housekeeping"}


def idem(key="idem-test-0001"):
    return {"Idempotency-Key": key}


# --- seed ------------------------------------------------------------------------------


def test_seed_is_entirely_synthetic():
    seed = build_seed()
    assert all(re.match(BED_ID_PATTERN, b) for b in seed.beds)
    assert all(re.match(ENCOUNTER_ID_PATTERN, e) for e in seed.encounters)
    assert all(re.match(STAFF_ID_PATTERN, s.staff_id) for s in seed.roster)


def test_seed_is_deterministic():
    a, b = build_seed(), build_seed()
    assert {k: v.status for k, v in a.beds.items()} == {k: v.status for k, v in b.beds.items()}


# --- housekeeping ------------------------------------------------------------------------


def test_work_order_create_is_idempotent(client):
    r1 = client.post("/housekeeping/work-orders", json=WO_BODY, headers=idem())
    r2 = client.post("/housekeeping/work-orders", json=WO_BODY, headers=idem())
    assert r1.status_code == 201 and r2.status_code == 200
    assert r2.headers["Idempotent-Replay"] == "true"
    assert r1.json()["work_order_id"] == r2.json()["work_order_id"]
    assert len(client.get("/housekeeping/work-orders", params={"bed_id": BED}).json()) == 1


def test_work_order_assigned_to_on_shift_housekeeper(client):
    wo = client.post("/housekeeping/work-orders", json=WO_BODY, headers=idem()).json()
    roster = {s["staff_id"]: s for s in client.get("/housekeeping/roster").json()}
    assert roster[wo["assigned_to"]]["on_shift"] and roster[wo["assigned_to"]]["role"] == "housekeeper"


def test_idempotency_key_reuse_with_different_body_rejected(client):
    client.post("/housekeeping/work-orders", json=WO_BODY, headers=idem())
    r = client.post("/housekeeping/work-orders", json=WO_BODY | {"priority": "urgent"}, headers=idem())
    assert r.status_code == 422


def test_writes_require_idempotency_key(client):
    assert client.post("/housekeeping/work-orders", json=WO_BODY).status_code == 400
    assert client.put(f"/beds/{BED}/status", json={"status": "ready", "actor": "t"}).status_code == 400


def test_injected_write_failure_then_retry_succeeds_once(client):
    client.put("/admin/faults", json={"fail_next_work_order_writes": 1})
    assert client.post("/housekeeping/work-orders", json=WO_BODY, headers=idem()).status_code == 503
    assert client.post("/housekeeping/work-orders", json=WO_BODY, headers=idem()).status_code == 201
    assert len(client.get("/housekeeping/work-orders", params={"bed_id": BED}).json()) == 1


def test_complete_work_order_emits_valid_event(client):
    wo = client.post("/housekeeping/work-orders", json=WO_BODY, headers=idem()).json()
    r = client.post(
        f"/housekeeping/work-orders/{wo['work_order_id']}/complete",
        params={"emit": "false"},
        json={"completed_by": "SYN-STAFF-101"},
    )
    assert validate_event(r.json()["event"]).ok


# --- beds --------------------------------------------------------------------------------


def test_bed_status_write_and_readback(client):
    r = client.put(f"/beds/{BED}/status", json={"status": "cleaning", "actor": "t"}, headers=idem())
    assert r.status_code == 200
    assert client.get(f"/beds/{BED}").json()["status"] == "cleaning"


def test_silently_dropped_write_claims_success_but_readback_differs(client):
    before = client.get(f"/beds/{BED}").json()["status"]
    client.put("/admin/faults", json={"bed_write_silently_dropped": True})
    r = client.put(f"/beds/{BED}/status", json={"status": "ready", "actor": "t"}, headers=idem())
    assert r.status_code == 200 and r.json()["status"] == "ready"
    assert client.get(f"/beds/{BED}").json()["status"] == before
    writes = client.get("/admin/bed-writes", params={"bed_id": BED}).json()
    assert writes[-1]["applied"] is False


def test_bed_version_conflict(client):
    r = client.put(
        f"/beds/{BED}/status", json={"status": "cleaning", "actor": "t", "expected_version": 99}, headers=idem()
    )
    assert r.status_code == 409


def test_outage_returns_503_and_health_reports_it(client):
    client.put("/admin/faults", json={"beds_outage": True})
    assert client.get(f"/beds/{BED}").status_code == 503
    assert client.get("/health").json()["connectors"]["bed_management"] == "down"


def test_vacate_emits_valid_vacancy_event(client):
    r = client.post(f"/beds/{BED}/vacate", params={"emit": "false"})
    ev = r.json()["event"]
    assert ev["event_type"] == "vacancy_confirmed" and validate_event(ev).ok
    assert client.get(f"/beds/{BED}").json()["status"] == "vacant_dirty"


# --- EHR / staff portal ---------------------------------------------------------------------


def test_discharge_emits_event_but_does_not_vacate_bed(client):
    enc = client.get(f"/beds/{BED}").json()["current_encounter_id"]
    r = client.post(f"/ehr/encounters/{enc}/discharge", params={"emit": "false"})
    assert validate_event(r.json()["event"]).ok
    assert client.get(f"/beds/{BED}").json()["status"] == "occupied"
    assert client.get(f"/ehr/encounters/{enc}").json()["status"] == "discharged"


def test_inspection_events(client):
    wo = client.post("/housekeeping/work-orders", json=WO_BODY, headers=idem()).json()
    base = {"bed_id": BED, "work_order_id": wo["work_order_id"], "inspector_id": "SYN-STAFF-104"}
    ok = client.post("/staff-portal/inspections", params={"emit": "false"}, json=base | {"passed": True}).json()
    assert ok["event"]["event_type"] == "inspection_signed_off" and validate_event(ok["event"]).ok
    bad = client.post(
        "/staff-portal/inspections", params={"emit": "false"}, json=base | {"passed": False, "failure_reasons": ["dust"]}
    ).json()
    assert bad["event"]["event_type"] == "inspection_failed" and validate_event(bad["event"]).ok
    r = client.post("/staff-portal/inspections", params={"emit": "false"}, json=base | {"passed": False})
    assert r.status_code == 422


def test_reset_restores_seed(client):
    client.post(f"/beds/{BED}/vacate", params={"emit": "false"})
    client.post("/admin/reset")
    assert client.get(f"/beds/{BED}").json()["status"] == "occupied"
