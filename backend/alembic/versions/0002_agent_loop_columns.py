"""agent loop columns: case stage, plan priority, work order ref, milestone timestamps;
inbox delivery bookkeeping.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-10 01:52:16.495277
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = '0002'
down_revision: str | None = '0001'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('cases', schema=None) as batch_op:
        batch_op.add_column(sa.Column('stage', sa.String(length=40), server_default='new', nullable=False))
        batch_op.add_column(sa.Column('priority', sa.String(length=16), nullable=True))
        batch_op.add_column(sa.Column('work_order_id', sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column('discharge_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('vacancy_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('work_order_created_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('cleaned_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('signed_off_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('ready_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.create_index('ix_cases_encounter_id', ['encounter_id'], unique=False)

    with op.batch_alter_table('inbound_events', schema=None) as batch_op:
        batch_op.add_column(sa.Column('delivery_count', sa.Integer(), server_default='0', nullable=False))
        batch_op.add_column(sa.Column('outcome_reason', sa.String(length=64), nullable=True))



def downgrade() -> None:
    with op.batch_alter_table('inbound_events', schema=None) as batch_op:
        batch_op.drop_column('outcome_reason')
        batch_op.drop_column('delivery_count')

    with op.batch_alter_table('cases', schema=None) as batch_op:
        batch_op.drop_index('ix_cases_encounter_id')
        batch_op.drop_column('ready_at')
        batch_op.drop_column('signed_off_at')
        batch_op.drop_column('cleaned_at')
        batch_op.drop_column('work_order_created_at')
        batch_op.drop_column('vacancy_at')
        batch_op.drop_column('discharge_at')
        batch_op.drop_column('work_order_id')
        batch_op.drop_column('priority')
        batch_op.drop_column('stage')

