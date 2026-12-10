"""Runtime configuration (12-factor; env vars prefixed CAREFLOW_)."""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CAREFLOW_", env_file=".env", extra="ignore", populate_by_name=True)

    # "local" = developer machine / compose. Anything else is a deployed environment and must
    # pass `production_problems()` at startup (see app/hardening.py).
    environment: str = Field(default="local", pattern="^(local|dev|test|staging|prod)$")
    database_url: str = "sqlite+pysqlite:///./healthflow-dev.db"
    # Azure Database for PostgreSQL with Entra auth: the password is a short-lived token for the
    # app's managed identity (no stored DB password). The URL carries user/host/db only.
    database_entra_auth: bool = False
    mock_base_url: str = "http://localhost:8100"
    policy_version: str = "2026.12-p1"
    log_level: str = "INFO"
    # Value used to seed the kill-switch flag the first time the DB is initialised.
    # At runtime the persisted flag in `system_flags` is authoritative.
    kill_switch_default: bool = False
    # Clock-skew allowance for event timestamps.
    max_future_skew_seconds: int = Field(default=300, ge=0, le=3600)
    # Maximum accepted request body for /events, in bytes.
    max_event_bytes: int = Field(default=16_384, ge=1024)

    # --- Phase 2: agent loop ---------------------------------------------------------
    # How long a cleaned bed may wait for an inspection sign-off before escalation.
    inspection_timeout_seconds: int = Field(default=1800, ge=1)
    # Housekeeping SLA: max time from work-order creation to cleaning completion.
    work_order_sla_seconds: int = Field(default=3600, ge=1)
    # Bounded retries for transient (5xx / network) failures of a single external write.
    max_write_attempts: int = Field(default=3, ge=1, le=10)
    # Bounded write+read-back cycles before a verification failure escalates.
    max_verify_attempts: int = Field(default=3, ge=1, le=10)
    retry_backoff_seconds: float = Field(default=0.2, ge=0)
    http_timeout_seconds: float = Field(default=5.0, gt=0)
    # Worker
    worker_poll_seconds: float = Field(default=1.0, gt=0)
    worker_batch_size: int = Field(default=20, ge=1, le=500)
    worker_max_deliveries: int = Field(default=5, ge=1, le=50)
    # LLM: "fake" (deterministic, default, no key needed) or "azure".
    llm_provider: str = Field(default="fake", pattern="^(fake|azure)$")
    # LangGraph checkpoints: "auto" picks postgres for postgres URLs, else sqlite file.
    checkpoint_backend: str = Field(default="auto", pattern="^(auto|memory|sqlite|postgres)$")
    checkpoint_sqlite_path: str = "./healthflow-checkpoints.db"
    # Create/upgrade the checkpoint tables at startup. In Azure the migrate job does this
    # (`python -m app.setup_db`) and the runtime identity has no DDL rights.
    checkpoint_setup_on_start: bool = True

    # --- Phase 3: Control Center --------------------------------------------------------
    # "dev": HMAC-signed tokens for synthetic personas (local only). "entra": Phase 4.
    auth_mode: str = Field(default="dev", pattern="^(dev|entra)$")
    # Empty => a random per-process secret (tokens die on restart). Compose sets a fixed one.
    dev_auth_secret: str = ""
    token_ttl_seconds: int = Field(default=8 * 3600, ge=60)
    # Enables the "replay scenario" proxy to the mock systems. Never on outside local demos.
    demo_mode: bool = False

    # --- Phase 4: Microsoft Entra ID (auth_mode="entra") --------------------------------
    entra_tenant_id: str = ""
    # The API app registration's Application ID URI or client id (token "aud").
    entra_api_audience: str = ""
    # Public client (SPA) registration the Control Center signs in with.
    entra_spa_client_id: str = ""
    # Delegated scope the SPA requests, e.g. "api://careflow-healthflow/Access".
    entra_api_scope: str = ""
    # Overridable for sovereign clouds / tests; derived from the tenant when empty.
    entra_authority_host: str = "https://login.microsoftonline.com"
    entra_jwks_url: str = ""

    # --- Phase 4: Azure Service Bus transport (queue_backend="servicebus") -----------------
    queue_backend: str = Field(default="db", pattern="^(db|servicebus)$")
    servicebus_fully_qualified_namespace: str = ""  # e.g. sb-careflow-prod.servicebus.windows.net
    servicebus_queue_name: str = "healthflow-events"
    servicebus_max_wait_seconds: float = Field(default=2.0, gt=0)
    # Kill-switch/out-of-order deferrals are re-scheduled (not abandoned) so they never burn
    # the broker's max delivery count.
    servicebus_defer_seconds: int = Field(default=10, ge=1)

    # --- Phase 4: hospital system connectors --------------------------------------------
    # If set, every connector call carries a managed-identity bearer token for this scope
    # (e.g. "api://hospital-integration/.default"). Empty locally (mocks need no auth).
    hospital_api_scope: str = ""

    # --- Phase 4: Azure Monitor (OpenTelemetry). Empty => telemetry off. -----------------
    applicationinsights_connection_string: str = Field(default="", alias="APPLICATIONINSIGHTS_CONNECTION_STRING")


@lru_cache
def get_settings() -> Settings:
    return Settings()
