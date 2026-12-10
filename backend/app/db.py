"""Database engine / session management."""

from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings

PG_ENTRA_SCOPE = "https://ossrdbms-aad.database.windows.net/.default"


def attach_entra_password(engine: Engine, credential) -> None:
    """Azure Database for PostgreSQL + Entra auth: each NEW connection uses a fresh managed-
    identity token as its password (tokens last ~1h; pooled connections stay valid)."""

    @event.listens_for(engine, "do_connect")
    def _token(dialect, conn_rec, cargs, cparams):
        cparams["password"] = credential.get_token(PG_ENTRA_SCOPE).token
        cparams.setdefault("sslmode", "require")


def make_engine(url: str, *, entra_auth: bool = False, credential=None) -> Engine:
    kwargs: dict = {"future": True, "pool_pre_ping": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    if entra_auth:
        kwargs["pool_recycle"] = 45 * 60  # recycle before the token-authenticated session ages out
    engine = create_engine(url, **kwargs)
    if entra_auth:
        if credential is None:  # pragma: no cover - requires Azure
            from azure.identity import DefaultAzureCredential

            credential = DefaultAzureCredential()
        attach_entra_password(engine, credential)
    if url.startswith("sqlite"):

        @event.listens_for(engine, "connect")
        def _fk_on(dbapi_conn, _):  # pragma: no cover - trivial
            dbapi_conn.execute("PRAGMA foreign_keys=ON")

    return engine


_engine: Engine | None = None
_SessionLocal: sessionmaker[Session] | None = None


def get_engine() -> Engine:
    global _engine, _SessionLocal
    if _engine is None:
        s = get_settings()
        _engine = make_engine(s.database_url, entra_auth=s.database_entra_auth)
        _SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def set_engine(engine: Engine) -> None:
    """Override the engine (tests)."""
    global _engine, _SessionLocal
    _engine = engine
    _SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def get_session() -> Iterator[Session]:
    get_engine()
    assert _SessionLocal is not None
    session = _SessionLocal()
    try:
        yield session
    finally:
        session.close()
