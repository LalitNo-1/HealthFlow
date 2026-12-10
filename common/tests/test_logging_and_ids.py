import json
import logging

from careflow_common.ids import canonical_hash, idempotency_key
from careflow_common.logging import REDACTED, JsonFormatter, correlation_id_var, redact


def test_redact_nested_sensitive_keys():
    out = redact({"event_id": "e1", "payload": {"notes": "x"}, "nested": [{"notes": "secret", "ok": 1}]})
    assert out["event_id"] == "e1"
    assert out["payload"] == REDACTED
    assert out["nested"][0] == {"notes": REDACTED, "ok": 1}


def test_formatter_includes_correlation_id_and_redacts_fields():
    token = correlation_id_var.set("corr-test-123")
    try:
        record = logging.LogRecord("t", logging.INFO, __file__, 1, "hello", None, None)
        record.fields = {"event_id": "e1", "notes": "SENSITIVE-MARKER"}
        line = JsonFormatter("svc").format(record)
    finally:
        correlation_id_var.reset(token)
    parsed = json.loads(line)
    assert parsed["correlation_id"] == "corr-test-123"
    assert "SENSITIVE-MARKER" not in line


def test_idempotency_key_is_deterministic_and_scoped():
    a = idempotency_key("case-1", "create_work_order", "SYN-BED-3A-01")
    assert a == idempotency_key("case-1", "create_work_order", "SYN-BED-3A-01")
    assert a != idempotency_key("case-2", "create_work_order", "SYN-BED-3A-01")
    assert a != idempotency_key("case-1", "update_bed_status", "SYN-BED-3A-01")
    assert 8 <= len(a) <= 128


def test_canonical_hash_ignores_key_order():
    assert canonical_hash({"a": 1, "b": 2}) == canonical_hash({"b": 2, "a": 1})
