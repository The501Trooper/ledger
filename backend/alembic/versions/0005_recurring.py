"""recurring series

Revision ID: 0005
Revises: 0004
Create Date: 2026-10-09 21:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0005'
down_revision: str | None = '0004'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('recurring_series',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('payee_id', sa.Integer(), nullable=True),
    sa.Column('normalized_key', sa.String(length=500), nullable=True),
    sa.Column('cadence', sa.String(length=10), nullable=False),
    sa.Column('expected_amount_cents', sa.Integer(), nullable=False),
    sa.Column('amount_tolerance_pct', sa.Integer(), nullable=False),
    sa.Column('first_date', sa.Date(), nullable=False),
    sa.Column('last_date', sa.Date(), nullable=False),
    sa.Column('next_expected_date', sa.Date(), nullable=False),
    sa.Column('state', sa.String(length=10), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
    sa.CheckConstraint("cadence IN ('weekly','biweekly','monthly','quarterly','yearly')", name='ck_recurring_series_cadence'),
    sa.CheckConstraint("state IN ('detected','confirmed','dismissed')", name='ck_recurring_series_state'),
    sa.ForeignKeyConstraint(['payee_id'], ['payees.id'], name='fk_recurring_series_payee_id', ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('recurring_series', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_recurring_series_state'), ['state'], unique=False)

    op.create_table('recurring_members',
    sa.Column('series_id', sa.Integer(), nullable=False),
    sa.Column('transaction_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['series_id'], ['recurring_series.id'], name='fk_recurring_members_series_id', ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['transaction_id'], ['transactions.id'], name='fk_recurring_members_transaction_id', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('series_id', 'transaction_id'),
    sa.UniqueConstraint('transaction_id')
    )


def downgrade() -> None:
    op.drop_table('recurring_members')
    with op.batch_alter_table('recurring_series', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_recurring_series_state'))
    op.drop_table('recurring_series')
