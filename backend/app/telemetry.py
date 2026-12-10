"""Azure Monitor (OpenTelemetry) — opt-in via APPLICATIONINSIGHTS_CONNECTION_STRING.

Exports traces and metrics (request timings, dependency calls, exceptions) to Application
Insights. Application LOGS are deliberately NOT exported through OpenTelemetry: our stdout JSON
logs are already redacted and correlation-tagged, and Container Apps ships them to Log Analytics.
Exporting log records via OTel would bypass that redaction path. We point the log exporter at
a dedicated logger that nothing writes to.
"""

from __future__ import annotations

import logging

from app.config import Settings

logger = logging.getLogger("healthflow.telemetry")
_configured = False


def configure_telemetry(settings: Settings, service_name: str, app=None) -> bool:
    global _configured
    if _configured or not settings.applicationinsights_connection_string:
        return False
    try:
        from azure.monitor.opentelemetry import configure_azure_monitor
    except ImportError:  # optional dependency (backend[azure])
        logger.warning("azure-monitor-opentelemetry not installed; telemetry disabled")
        return False
    configure_azure_monitor(
        connection_string=settings.applicationinsights_connection_string,
        logger_name="healthflow.otel-unused",  # see module docstring: no log export
        resource_attributes={"service.name": service_name, "deployment.environment": settings.environment},
        instrumentation_options={"fastapi": {"enabled": app is not None}, "psycopg2": {"enabled": False}},
    )
    if app is not None:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

        # Never record request/response bodies; exclude health probes from traces.
        FastAPIInstrumentor.instrument_app(app, excluded_urls="health,health/ready")
    _configured = True
    return True
