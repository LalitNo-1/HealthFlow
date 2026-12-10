"""Production guardrails: refuse to start a deployed environment with local-only settings.

Called at backend and worker startup. A misconfiguration fails fast and loudly instead of
silently running with dev sign-in, demo endpoints, a SQLite file or an API key.
"""

from __future__ import annotations

import os
from typing import Any

from sqlalchemy.engine import make_url

from app.config import Settings


class UnsafeConfiguration(RuntimeError):
    pass


def production_problems(s: Settings, env: dict[str, str] | None = None) -> list[str]:
    if s.environment == "local":
        return []
    env = dict(os.environ) if env is None else env
    problems: list[str] = []
    if s.auth_mode != "entra":
        problems.append("auth_mode must be 'entra' (dev personas are local-only)")
    elif not (s.entra_tenant_id and s.entra_api_audience):
        problems.append("entra_tenant_id and entra_api_audience are required")
    if s.demo_mode:
        problems.append("demo_mode must be false (scenario replay resets connected systems)")
    if s.dev_auth_secret:
        problems.append("dev_auth_secret must be unset outside local")
    if not s.database_url.startswith("postgresql"):
        problems.append("database_url must be PostgreSQL")
    elif make_url(s.database_url).password:
        problems.append("database_url must not embed a password")
    if not s.database_entra_auth:
        problems.append("database_entra_auth must be true (managed identity, no stored DB password)")
    if s.queue_backend != "servicebus" or not s.servicebus_fully_qualified_namespace:
        problems.append("queue_backend must be 'servicebus' with servicebus_fully_qualified_namespace set")
    if s.checkpoint_backend not in ("auto", "postgres"):
        problems.append("checkpoint_backend must be postgres (durable across replicas)")
    if not s.mock_base_url.startswith("https://") and s.environment in ("staging", "prod"):
        problems.append("hospital systems base URL must use https in staging/prod")
    if env.get("AZURE_OPENAI_API_KEY"):
        problems.append("AZURE_OPENAI_API_KEY must be unset: use the managed identity")
    if s.llm_provider == "azure" and not (env.get("AZURE_OPENAI_ENDPOINT") and env.get("AZURE_OPENAI_DEPLOYMENT")):
        problems.append("AZURE_OPENAI_ENDPOINT and AZURE_OPENAI_DEPLOYMENT are required for llm_provider=azure")
    return problems


def enforce(s: Settings, **kw: Any) -> None:
    problems = production_problems(s, **kw)
    if problems:
        raise UnsafeConfiguration(f"refusing to start environment '{s.environment}': " + "; ".join(problems))
