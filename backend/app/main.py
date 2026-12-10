"""HealthFlow FastAPI application."""

from __future__ import annotations

import re
import uuid
from contextlib import asynccontextmanager

from careflow_common.domain import CORRELATION_ID_PATTERN
from careflow_common.logging import configure_logging, correlation_id_var
from fastapi import FastAPI, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api import auth, cases, control, events, ops
from app.config import get_settings
from app.db import get_engine
from app.flags import ensure_default_flags
from app.hardening import enforce
from app.telemetry import configure_telemetry

_CORR_RE = re.compile(CORRELATION_ID_PATTERN)


@asynccontextmanager
async def lifespan(app_: FastAPI):
    settings = get_settings()
    configure_logging("healthflow-backend", settings.log_level)
    enforce(settings)  # deployed environments refuse local-only settings
    configure_telemetry(settings, "healthflow-backend", app_)
    with Session(get_engine()) as s:
        ensure_default_flags(s)
    yield


app = FastAPI(
    title="CareFlow AI - HealthFlow",
    version="0.1.0",
    description="Event-driven bed-turnover automation. SYNTHETIC DATA ONLY.",
    lifespan=lifespan,
)


@app.middleware("http")
async def correlation_middleware(request: Request, call_next):
    incoming = request.headers.get("x-correlation-id", "")
    corr = incoming if _CORR_RE.match(incoming) else f"corr-{uuid.uuid4()}"
    token = correlation_id_var.set(corr)
    try:
        response = await call_next(request)
    finally:
        correlation_id_var.reset(token)
    response.headers["x-correlation-id"] = corr
    return response


@app.get("/health", tags=["health"])
def health() -> dict:
    return {"status": "ok", "service": "healthflow-backend", "policy_version": get_settings().policy_version}


@app.get("/health/ready", tags=["health"])
def ready() -> dict:
    with get_engine().connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"status": "ready"}


app.include_router(events.router)
app.include_router(control.router)
app.include_router(cases.router)
app.include_router(ops.router)
app.include_router(auth.router)
