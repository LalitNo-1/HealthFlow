"""LangGraph checkpointer factory (cases survive worker restarts)."""

from __future__ import annotations

import sqlite3

from app.config import Settings


def make_checkpointer(settings: Settings):
    backend = settings.checkpoint_backend
    if backend == "auto":
        backend = "postgres" if settings.database_url.startswith("postgresql") else "sqlite"

    if backend == "memory":
        from langgraph.checkpoint.memory import InMemorySaver

        return InMemorySaver()
    if backend == "sqlite":
        from langgraph.checkpoint.sqlite import SqliteSaver

        saver = SqliteSaver(sqlite3.connect(settings.checkpoint_sqlite_path, check_same_thread=False))
        saver.setup()
        return saver

    import psycopg
    from langgraph.checkpoint.postgres import PostgresSaver
    from psycopg.rows import dict_row

    url = settings.database_url.replace("postgresql+psycopg://", "postgresql://")
    if settings.database_entra_auth:  # pragma: no cover - requires Azure
        # A small pool whose new connections each authenticate with a fresh managed-identity
        # token, and which replaces broken connections (a single long-lived one would not recover).
        from azure.identity import DefaultAzureCredential
        from psycopg_pool import ConnectionPool

        from app.db import PG_ENTRA_SCOPE

        credential = DefaultAzureCredential()

        class EntraConnection(psycopg.Connection):
            @classmethod
            def connect(cls, conninfo: str = "", **kwargs):
                kwargs["password"] = credential.get_token(PG_ENTRA_SCOPE).token
                kwargs.setdefault("sslmode", "require")
                return super().connect(conninfo, **kwargs)

        pool = ConnectionPool(url, connection_class=EntraConnection, min_size=1, max_size=4, max_lifetime=45 * 60,
                              kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
                              check=ConnectionPool.check_connection, open=True)
        saver = PostgresSaver(pool)
    else:
        conn = psycopg.connect(url, autocommit=True, prepare_threshold=0, row_factory=dict_row)
        saver = PostgresSaver(conn)
    if settings.checkpoint_setup_on_start:
        saver.setup()
    return saver
