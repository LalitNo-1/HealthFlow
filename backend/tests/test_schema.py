import uuid

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from careflow_common.domain import CaseState
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError

from alembic import command
from app.models import Base, Case
from tests.conftest import alembic_config

EXPECTED_TABLES = {
    "inbound_events",
    "dead_letters",
    "cases",
    "case_evidence",
    "action_receipts",
    "verifications",
    "approvals",
    "exception_queue",
    "audit_log",
    "system_flags",
}


def test_migration_creates_all_tables(engine):
    assert EXPECTED_TABLES <= set(inspect(engine).get_table_names())


def test_models_and_migrations_do_not_drift(engine):
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == []


def test_downgrade_to_base_and_back(db_url, engine):
    cfg = alembic_config(db_url)
    command.downgrade(cfg, "base")
    assert not (EXPECTED_TABLES & set(inspect(engine).get_table_names()))
    command.upgrade(cfg, "head")


def _case(bed: str, state: CaseState = CaseState.RECEIVED) -> Case:
    return Case(id=uuid.uuid4(), bed_id=bed, state=state, policy_version="test", correlation_id="corr-test-0001")


def test_only_one_open_case_per_bed(session):
    session.add(_case("SYN-BED-3A-01"))
    session.commit()
    session.add(_case("SYN-BED-3A-01"))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_closed_cases_do_not_block_a_new_case(session):
    session.add(_case("SYN-BED-3A-01", CaseState.VERIFIED))
    session.add(_case("SYN-BED-3A-01", CaseState.ESCALATED))
    session.add(_case("SYN-BED-3A-01"))
    session.commit()


def test_invalid_case_state_rejected_by_db(session):
    session.add(_case("SYN-BED-3A-02"))
    session.commit()
    from sqlalchemy import text

    with pytest.raises(IntegrityError):
        session.execute(text("UPDATE cases SET state='ready_without_inspection'"))
        session.commit()
    session.rollback()
