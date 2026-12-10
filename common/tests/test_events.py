from datetime import UTC, datetime, timedelta

import pytest
from careflow_common.events import (
    AUTHORITATIVE_SOURCE,
    EventType,
    IssueCode,
    build_event,
    validate_event,
)

BED = "SYN-BED-3A-01"
WARD = "SYN-WARD-3A"

VALID_PAYLOADS = {
    EventType.DISCHARGE_CONFIRMED: {"bed_id": BED, "encounter_id": "SYN-ENC-01001", "ward": WARD},
    EventType.VACANCY_CONFIRMED: {"bed_id": BED, "ward": WARD, "encounter_id": "SYN-ENC-01001"},
    EventType.CLEANING_COMPLETED: {
        "bed_id": BED,
        "work_order_id": "SYN-WO-000001",
        "cleaning_category": "discharge_terminal",
        "completed_by": "SYN-STAFF-101",
    },
    EventType.INSPECTION_SIGNED_OFF: {
        "bed_id": BED,
        "work_order_id": "SYN-WO-000001",
        "inspector_id": "SYN-STAFF-104",
        "checklist_passed": True,
    },
    EventType.INSPECTION_FAILED: {
        "bed_id": BED,
        "work_order_id": "SYN-WO-000001",
        "inspector_id": "SYN-STAFF-104",
        "failure_reasons": ["residue on rail"],
    },
}


def codes(result):
    return {i.code for i in result.issues}


@pytest.mark.parametrize("event_type", list(EventType))
def test_valid_event_of_every_type(event_type):
    result = validate_event(build_event(event_type, VALID_PAYLOADS[event_type]))
    assert result.ok, result.issues
    assert result.envelope.source == AUTHORITATIVE_SOURCE[event_type]


def test_every_event_type_has_one_authoritative_source():
    assert set(AUTHORITATIVE_SOURCE) == set(EventType)


def test_non_object_rejected():
    assert codes(validate_event(["not", "a", "dict"])) == {IssueCode.SCHEMA_INVALID}


def test_missing_envelope_field():
    ev = build_event(EventType.VACANCY_CONFIRMED, VALID_PAYLOADS[EventType.VACANCY_CONFIRMED])
    del ev["correlation_id"]
    assert codes(validate_event(ev)) == {IssueCode.SCHEMA_INVALID}


def test_unknown_envelope_field_rejected():
    ev = build_event(EventType.VACANCY_CONFIRMED, VALID_PAYLOADS[EventType.VACANCY_CONFIRMED])
    ev["priority_override"] = "high"
    assert IssueCode.SCHEMA_INVALID in codes(validate_event(ev))


def test_unknown_payload_field_rejected():
    payload = VALID_PAYLOADS[EventType.VACANCY_CONFIRMED] | {"diagnosis": "x"}
    assert IssueCode.PAYLOAD_INVALID in codes(validate_event(build_event(EventType.VACANCY_CONFIRMED, payload)))


def test_unsupported_schema_version():
    ev = build_event(EventType.VACANCY_CONFIRMED, VALID_PAYLOADS[EventType.VACANCY_CONFIRMED], schema_version="2.0")
    assert codes(validate_event(ev)) == {IssueCode.UNSUPPORTED_VERSION}


def test_non_authoritative_source_rejected():
    ev = build_event(
        EventType.INSPECTION_SIGNED_OFF, VALID_PAYLOADS[EventType.INSPECTION_SIGNED_OFF], source="housekeeping"
    )
    assert codes(validate_event(ev)) == {IssueCode.NON_AUTHORITATIVE_SOURCE}


def test_signoff_requires_checklist_passed_true():
    payload = VALID_PAYLOADS[EventType.INSPECTION_SIGNED_OFF] | {"checklist_passed": False}
    assert IssueCode.PAYLOAD_INVALID in codes(validate_event(build_event(EventType.INSPECTION_SIGNED_OFF, payload)))


def test_entity_mismatch():
    ev = build_event(EventType.VACANCY_CONFIRMED, VALID_PAYLOADS[EventType.VACANCY_CONFIRMED])
    ev["entity_id"] = "SYN-BED-3A-02"
    assert codes(validate_event(ev)) == {IssueCode.ENTITY_MISMATCH}


def test_naive_timestamp_rejected():
    ev = build_event(EventType.VACANCY_CONFIRMED, VALID_PAYLOADS[EventType.VACANCY_CONFIRMED])
    ev["occurred_at"] = "2026-01-01T10:00:00"
    assert IssueCode.SCHEMA_INVALID in codes(validate_event(ev))


def test_future_timestamp_rejected():
    future = datetime.now(UTC) + timedelta(hours=1)
    ev = build_event(EventType.VACANCY_CONFIRMED, VALID_PAYLOADS[EventType.VACANCY_CONFIRMED], occurred_at=future)
    assert codes(validate_event(ev)) == {IssueCode.TIMESTAMP_IN_FUTURE}


@pytest.mark.parametrize("bad_bed", ["BED-12", "SYN-BED-3a-01", "12345", "SYN-BED-3A-01; DROP TABLE"])
def test_non_synthetic_ids_rejected(bad_bed):
    payload = VALID_PAYLOADS[EventType.VACANCY_CONFIRMED] | {"bed_id": bad_bed}
    assert not validate_event(build_event(EventType.VACANCY_CONFIRMED, payload)).ok


@pytest.mark.parametrize(
    "note",
    [
        "call daughter on 555-123-4567",
        "email jane.doe@example.com",
        "ssn 123-45-6789",
        "MRN: 00123456",
        "id 1234567890",
    ],
)
def test_phi_like_free_text_rejected_without_echoing_value(note):
    payload = VALID_PAYLOADS[EventType.VACANCY_CONFIRMED] | {"notes": note}
    result = validate_event(build_event(EventType.VACANCY_CONFIRMED, payload))
    assert IssueCode.NON_SYNTHETIC_DATA in codes(result)
    rendered = " ".join(f"{i.field} {i.message}" for i in result.issues)
    assert note not in rendered


def test_synthetic_ids_in_free_text_do_not_trigger_guard():
    payload = VALID_PAYLOADS[EventType.VACANCY_CONFIRMED] | {
        "notes": "moved from SYN-BED-3A-02, ref SYN-ENC-01001, by SYN-STAFF-101"
    }
    assert validate_event(build_event(EventType.VACANCY_CONFIRMED, payload)).ok


def test_notes_length_capped():
    payload = VALID_PAYLOADS[EventType.VACANCY_CONFIRMED] | {"notes": "x" * 1001}
    assert IssueCode.PAYLOAD_INVALID in codes(validate_event(build_event(EventType.VACANCY_CONFIRMED, payload)))


def test_pydantic_errors_do_not_echo_input():
    payload = VALID_PAYLOADS[EventType.VACANCY_CONFIRMED] | {"bed_id": "REAL-BED-SECRET-77"}
    result = validate_event(build_event(EventType.VACANCY_CONFIRMED, payload))
    assert all("REAL-BED-SECRET-77" not in (i.message + (i.field or "")) for i in result.issues)
