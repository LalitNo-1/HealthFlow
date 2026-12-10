"""Mock hospital systems service (single FastAPI app, one router per system)."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager

from careflow_common.logging import configure_logging
from fastapi import FastAPI

from mock_systems.routers import admin, beds, ehr, housekeeping, resources, scenarios, staff_portal


@asynccontextmanager
async def lifespan(_: FastAPI):
    configure_logging("mock-systems", os.environ.get("MOCK_LOG_LEVEL", "INFO"))
    yield


app = FastAPI(
    title="CareFlow Mock Hospital Systems",
    version="0.1.0",
    description="Sandbox EHR, Bed Management, Housekeeping, Resources, Staff Portal. SYNTHETIC DATA ONLY.",
    lifespan=lifespan,
)


@app.get("/health", tags=["health"])
def health() -> dict:
    return {"status": "ok", "service": "mock-systems", "connectors": admin.connector_health()}


for r in (ehr.router, beds.router, housekeeping.router, staff_portal.router, resources.router, admin.router, scenarios.router):
    app.include_router(r)
