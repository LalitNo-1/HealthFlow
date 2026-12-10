"""Identifier and hashing helpers."""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any


def new_correlation_id() -> str:
    return f"corr-{uuid.uuid4()}"


def new_event_id() -> str:
    return f"evt-{uuid.uuid4()}"


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def canonical_hash(value: Any) -> str:
    """Stable SHA-256 of a JSON-able value. Used to detect event_id reuse with different content."""
    return hashlib.sha256(canonical_json(value).encode()).hexdigest()


def idempotency_key(case_id: str, action: str, target: str, attempt_scope: str = "v1") -> str:
    """Deterministic idempotency key for an external write.

    The same (case, action, target) always yields the same key, so a retry, a duplicate
    event, or a restart after a crash can never produce a second side effect.
    """
    digest = hashlib.sha256(f"{case_id}|{action}|{target}|{attempt_scope}".encode()).hexdigest()[:32]
    return f"idem-{action}-{digest}"
