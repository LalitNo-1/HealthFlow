import json
import logging

from careflow_common.events import EventType, build_event
from careflow_common.logging import JsonFormatter
from sqlalchemy import func, select, text

from app.models import AuditLog, DeadLetter, InboundEvent

BED = "SYN-BED-3A-01"


def vacancy(**kw):
    payload = {"bed_id": BED, "ward": "SYN-WARD-3A", "encounter_id": "SYN-ENC-01001"} | kw.pop("payload", {})
    return build_event(EventType.VACANCY_CONFIRMED, payload, **kw)


def count(session, model):
    return session.execute(select(func.count()).select_from(model)).scalar_one()


def test_valid_event_accepted_and_audited(client, session):
    ev = vacancy()
    r = client.post("/events", json=ev)
    assert r.status_code == 202
    assert r.json()["status"] == "accepted"
    row = session.execute(select(InboundEvent)).scalar_one()
    assert row.event_id == ev["event_id"] and row.status.value == "accepted"
    actions = session.execute(select(AuditLog.action)).scalars().all()
    assert "event.accepted" in actions


def test_exact_duplicate_is_ignored_not_stored_twice(client, session):
    ev = vacancy()
    assert client.post("/events", json=ev).json()["status"] == "accepted"
    r = client.post("/events", json=ev)
    assert r.status_code == 202 and r.json()["status"] == "duplicate"
    assert count(session, InboundEvent) == 1
    assert count(session, DeadLetter) == 0


def test_event_id_reuse_with_different_content_dead_lettered(client, session):
    ev = vacancy()
    client.post("/events", json=ev)
    tampered = dict(ev, payload=dict(ev["payload"], ward="SYN-WARD-4B"))
    r = client.post("/events", json=tampered)
    assert r.status_code == 409
    assert r.json()["reason_code"] == "EVENT_ID_CONFLICT"
    assert count(session, InboundEvent) == 1


def test_invalid_event_dead_lettered(client, session):
    ev = vacancy(source="housekeeping")
    r = client.post("/events", json=ev)
    assert r.status_code == 422
    body = r.json()
    assert body["status"] == "dead_lettered" and body["reason_code"] == "NON_AUTHORITATIVE_SOURCE"
    dl = session.execute(select(DeadLetter)).scalar_one()
    assert dl.raw_body is not None  # synthetic body retained for operator review
    assert count(session, InboundEvent) == 0


def test_non_synthetic_body_is_not_retained(client, session):
    r = client.post("/events", json=vacancy(payload={"notes": "call 555-123-4567"}))
    assert r.status_code == 422 and r.json()["reason_code"] == "NON_SYNTHETIC_DATA"
    dl = session.execute(select(DeadLetter)).scalar_one()
    assert dl.raw_body is None
    # Must be SQL NULL, not a JSON 'null' literal.
    assert session.execute(text("SELECT count(*) FROM dead_letters WHERE raw_body IS NULL")).scalar_one() == 1
    assert "555-123-4567" not in json.dumps(dl.issues)


def test_invalid_json_dead_lettered(client, session):
    r = client.post("/events", content=b"{not json", headers={"content-type": "application/json"})
    assert r.status_code == 422 and r.json()["reason_code"] == "INVALID_JSON"
    assert count(session, DeadLetter) == 1


def test_oversized_event_rejected(client):
    r = client.post("/events", json=vacancy(payload={"notes": "x" * 20_000}))
    assert r.status_code == 413


def test_dead_letter_listing_requires_sign_in_and_hides_raw_body(client, login):
    client.post("/events", json=vacancy(schema_version="9.9"))
    assert client.get("/dead-letters").status_code == 401
    assert client.get("/events/dead-letters").status_code in (404, 405)  # old unauthenticated route is gone
    items = client.get("/dead-letters", headers=login()).json()
    assert items[0]["reason_code"] == "UNSUPPORTED_VERSION"
    assert items[0]["stage"] == "ingest" and items[0]["replayable"] is False
    assert "raw_body" not in items[0]


def test_correlation_id_header_echoed_or_generated(client):
    r = client.get("/health", headers={"x-correlation-id": "corr-abc-12345"})
    assert r.headers["x-correlation-id"] == "corr-abc-12345"
    r = client.get("/health", headers={"x-correlation-id": "bad id with spaces"})
    assert r.headers["x-correlation-id"].startswith("corr-")


def test_no_payload_content_in_logs(client, caplog):
    marker = "UNIQUE-NOTE-MARKER-SYN-ONLY"
    with caplog.at_level(logging.DEBUG):
        client.post("/events", json=vacancy(payload={"notes": marker}))
        client.post("/events", json=vacancy(source="housekeeping", payload={"notes": marker}))
    fmt = JsonFormatter("test")
    rendered = "\n".join(fmt.format(r) for r in caplog.records)
    assert caplog.records, "expected ingest to log"
    assert marker not in rendered
