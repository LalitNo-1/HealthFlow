import pytest
from sqlalchemy import text
from sqlalchemy.exc import DatabaseError

from app.audit import record_audit, verify_chain
from app.flags import actions_halted, get_flag, queue_paused, set_flag
from app.models import KILL_SWITCH, QUEUE_PAUSED, SystemFlag


def test_migration_seeds_flags_off(session):
    assert get_flag(session, KILL_SWITCH) is False
    assert get_flag(session, QUEUE_PAUSED) is False


def test_missing_kill_switch_fails_safe(session):
    session.delete(session.get(SystemFlag, KILL_SWITCH))
    session.commit()
    assert actions_halted(session) is True


def test_kill_switch_also_pauses_queue(session):
    set_flag(session, KILL_SWITCH, True, updated_by="staff:SYN-STAFF-105", reason="drill")
    assert actions_halted(session) and queue_paused(session)


def test_flag_api_toggle_is_audited_as_the_signed_in_user(client, login, session):
    hdr = login("SYN-STAFF-904")
    # A body-supplied updated_by is ignored: the actor is the token's user.
    r = client.put("/control/flags/kill_switch", headers=hdr, json={"enabled": True, "updated_by": "SYN-STAFF-105"})
    assert r.status_code == 200 and r.json()["enabled"] is True and r.json()["updated_by"] == "staff:SYN-STAFF-904"
    flags = {f["key"]: f["enabled"] for f in client.get("/control/flags", headers=hdr).json()}
    assert flags == {"kill_switch": True, "queue_paused": False}
    assert client.get("/control/audit/verify", headers=hdr).json()["chain_ok"] is True


def test_flag_api_requires_auth_and_control_role(client, login):
    body = {"enabled": True}
    assert client.put("/control/flags/kill_switch", json=body).status_code == 401
    assert client.put("/control/flags/kill_switch", json=body, headers=login("SYN-STAFF-905")).status_code == 403
    assert client.put("/control/flags/kill_switch", json=body, headers=login("SYN-STAFF-903")).status_code == 403
    assert client.put("/control/flags/kill_switch", json=body, headers=login("SYN-STAFF-901")).status_code == 200


def test_flag_api_rejects_non_synthetic_staff_id(client, login):
    r = client.put("/control/flags/kill_switch", headers=login(), json={"enabled": True, "updated_by": "alice"})
    assert r.status_code == 422


def test_unknown_flag_404(client, login):
    r = client.put("/control/flags/self_destruct", headers=login(), json={"enabled": True})
    assert r.status_code == 404


def test_audit_chain_verifies(session):
    for i in range(3):
        record_audit(session, actor="system:test", action=f"step.{i}", outcome="succeeded")
    session.commit()
    assert verify_chain(session) == (True, None)


def test_audit_details_are_redacted(session):
    e = record_audit(session, actor="system:test", action="x", outcome="info", details={"payload": {"notes": "n"}})
    assert e.details == {"payload": "[REDACTED]"}


def test_audit_log_is_append_only(session):
    record_audit(session, actor="system:test", action="x", outcome="info")
    session.commit()
    with pytest.raises(DatabaseError):
        session.execute(text("UPDATE audit_log SET outcome='tampered'"))
    session.rollback()
    with pytest.raises(DatabaseError):
        session.execute(text("DELETE FROM audit_log"))
    session.rollback()


def test_tampering_detected_by_chain(session):
    for i in range(3):
        record_audit(session, actor="system:test", action=f"step.{i}", outcome="succeeded")
    session.commit()
    session.execute(text("DROP TRIGGER audit_log_no_update"))  # simulate an attacker with DDL rights
    session.execute(text("UPDATE audit_log SET outcome='tampered' WHERE action='step.1'"))
    session.commit()
    ok, bad = verify_chain(session)
    assert ok is False and bad is not None
