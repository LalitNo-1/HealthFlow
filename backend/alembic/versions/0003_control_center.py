"""control center: exception acknowledgement/resolution fields, service heartbeats.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON = sa.JSON(none_as_null=True).with_variant(postgresql.JSONB(none_as_null=True), "postgresql")


def upgrade() -> None:
    with op.batch_alter_table("exception_queue", schema=None) as batch_op:
        batch_op.add_column(sa.Column("acknowledged_by", sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column("resolution_code", sa.String(length=40), nullable=True))
        batch_op.add_column(sa.Column("resolution_note", sa.String(length=500), nullable=True))

    op.create_table(
        "service_heartbeats",
        sa.Column("service", sa.String(length=64), primary_key=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("details", _JSON, nullable=True),
    )


def downgrade() -> None:
    op.drop_table("service_heartbeats")
    with op.batch_alter_table("exception_queue", schema=None) as batch_op:
        batch_op.drop_column("resolution_note")
        batch_op.drop_column("resolution_code")
        batch_op.drop_column("acknowledged_by")
