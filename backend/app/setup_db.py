"""One-off schema setup for deployed environments (run by the migrate Container Apps Job).

    python -m app.setup_db

1. Alembic migrations to head (application tables, triggers, indexes).
2. LangGraph checkpoint tables (PostgresSaver.setup()).

Runs as the *migrate* managed identity (PostgreSQL Entra admin). The runtime identity only gets
data privileges (infra/postgres/grant-app-role.sql), so the app can never alter the schema or
the audit log's protections.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from alembic.config import Config

from alembic import command
from app.checkpoint import make_checkpointer
from app.config import get_settings
from app.hardening import enforce

BACKEND_DIR = Path(__file__).resolve().parents[1]
_IDENT = re.compile(r"^[A-Za-z0-9_-]{1,63}$")


def grant_statements(principal: str, database: str) -> list[str]:
    """Least-privilege grants for the runtime identity (re-applied on every deploy).

    DML on application tables, but the audit log is INSERT/SELECT only (the DB triggers already
    block UPDATE/DELETE; this removes the privilege too), and no DDL anywhere."""
    for name in (principal, database):
        if not _IDENT.match(name):
            raise ValueError(f"unsafe identifier: {name!r}")
    p, d = f'"{principal}"', f'"{database}"'
    return [
        f"GRANT CONNECT ON DATABASE {d} TO {p}",
        f"GRANT USAGE ON SCHEMA public TO {p}",
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {p}",
        f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {p}",
        f"REVOKE UPDATE, DELETE, TRUNCATE ON audit_log FROM {p}",
        f"REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON alembic_version FROM {p}",
        f"REVOKE CREATE ON SCHEMA public FROM {p}",
    ]


def grant_app_role(principal: str) -> None:  # pragma: no cover - requires Azure PostgreSQL
    """Create the runtime identity's Entra-mapped role (if needed) and apply the grants."""
    import psycopg
    from azure.identity import DefaultAzureCredential
    from sqlalchemy.engine import make_url

    from app.db import PG_ENTRA_SCOPE

    url = make_url(get_settings().database_url)
    token = DefaultAzureCredential().get_token(PG_ENTRA_SCOPE).token
    common = {"host": url.host, "port": url.port or 5432, "user": url.username, "password": token,
              "sslmode": "require", "autocommit": True}
    with psycopg.connect(dbname="postgres", **common) as conn:
        exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (principal,)).fetchone()
        if not exists:
            conn.execute("SELECT * FROM pgaadauth_create_principal(%s, false, false)", (principal,))
    with psycopg.connect(dbname=url.database, **common) as conn:
        for stmt in grant_statements(principal, url.database):
            conn.execute(stmt)


def main() -> None:  # pragma: no cover - deployment entrypoint
    settings = get_settings()
    enforce(settings)
    command.upgrade(Config(str(BACKEND_DIR / "alembic.ini")), "head")
    settings.checkpoint_setup_on_start = True
    make_checkpointer(settings)
    principal = os.environ.get("CAREFLOW_APP_DB_PRINCIPAL")
    if principal:
        grant_app_role(principal)
    print("schema ready")


if __name__ == "__main__":  # pragma: no cover
    main()
