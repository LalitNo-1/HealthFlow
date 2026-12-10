"""Helpers shared by the mock routers: idempotency, fault checks, event emission."""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

import httpx
from careflow_common.events import EventType, build_event
from careflow_common.ids import canonical_hash
from careflow_common.logging import log
from fastapi import Header, HTTPException

from mock_systems.state import STATE, IdempotencyRecord, now

logger = logging.getLogger("mock_systems")

# Tests may route emitted events in-process (e.g. httpx.ASGITransport(app=backend_app)).
EMIT_TRANSPORT: httpx.AsyncBaseTransport | None = None


def require_idempotency_key(
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> str:
    if not idempotency_key or not (8 <= len(idempotency_key) <= 128):
        raise HTTPException(status_code=400, detail="Idempotency-Key header (8-128 chars) is required for writes")
    return idempotency_key


def idempotent_lookup(scope: str, key: str, body: dict[str, Any]) -> IdempotencyRecord | None:
    """Return a stored response for a replayed key. Same key + different body => 422."""
    rec = STATE.idempotency.get((scope, key))
    if rec is None:
        return None
    if rec.request_hash != canonical_hash(body):
        raise HTTPException(status_code=422, detail="Idempotency-Key reused with a different request body")
    return rec


def idempotent_store(scope: str, key: str, body: dict[str, Any], status_code: int, response: dict) -> None:
    STATE.idempotency[(scope, key)] = IdempotencyRecord(canonical_hash(body), status_code, response)


async def apply_latency() -> None:
    if STATE.faults.latency_ms:
        await asyncio.sleep(STATE.faults.latency_ms / 1000)


def check_outage(flag: bool, system: str) -> None:
    if flag:
        raise HTTPException(status_code=503, detail=f"{system} unavailable (injected outage)")


def ingest_url() -> str:
    return os.environ.get("MOCK_BACKEND_INGEST_URL", "http://localhost:8000/events")


async def emit_event(
    event_type: EventType, payload: dict[str, Any], *, correlation_id: str | None, emit: bool
) -> dict[str, Any]:
    """Build an event from the authoritative source and (optionally) POST it to the backend."""
    event = build_event(event_type, payload, correlation_id=correlation_id, occurred_at=now())
    result: dict[str, Any] = {"event": event, "emitted": False}
    if not emit:
        return result
    try:
        async with httpx.AsyncClient(timeout=5.0, transport=EMIT_TRANSPORT) as client:
            resp = await client.post(
                ingest_url(), json=event, headers={"x-correlation-id": event["correlation_id"]}
            )
        result.update(emitted=resp.status_code < 300, backend_status=resp.status_code)
    except httpx.HTTPError as exc:
        result.update(emitted=False, backend_error=type(exc).__name__)
    log(
        logger,
        "event emitted",
        correlation_id=event["correlation_id"],
        event_id=event["event_id"],
        event_type=event["event_type"],
        emitted=result["emitted"],
    )
    return result
