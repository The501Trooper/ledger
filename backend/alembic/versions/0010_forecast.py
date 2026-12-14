"""forecast: recurring income/overrides/manual items, planned items, warning level

Revision ID: 0010
Revises: 0009
Create Date: 2026-10-11 12:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0010'
down_revision: str | None = '0009'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_CADENCE = "cadence IN ('weekly','biweekly','monthly','quarterly','yearly')"
NEW_CADENCE = "cadence IN ('weekly','biweekly','semimonthly','monthly','quarterly','yearly')"


def upgrade() -> None:
    with op.batch_alter_table('recurring_series', schema=None) as batch_op:
        batch_op.alter_column('cadence', existing_type=sa.String(length=10), type_=sa.String(length=12))
        batch_op.add_column(sa.Column('anchor_days', sa.String(length=8), nullable=True))
        batch_op.add_column(sa.Column('source', sa.String(length=10), server_default='detected', nullable=False))
        batch_op.add_column(sa.Column('name', sa.String(length=100), nullable=True))
        batch_op.add_column(sa.Column('account_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('amount_override_cents', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('amount_min_override_cents', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('amount_max_override_cents', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('cadence_override', sa.String(length=12), nullable=True))
        batch_op.add_column(sa.Column('next_date_override', sa.Date(), nullable=True))
        batch_op.create_foreign_key('fk_recurring_series_account_id', 'accounts', ['account_id'], ['id'], ondelete='SET NULL')
        batch_op.drop_constraint('ck_recurring_series_cadence', type_='check')
        batch_op.create_check_constraint('ck_recurring_series_cadence', NEW_CADENCE)
        batch_op.create_check_constraint('ck_recurring_series_source', "source IN ('detected','manual')")
    with op.batch_alter_table('account_groups', schema=None) as batch_op:
        batch_op.add_column(sa.Column('forecast_warning_cents', sa.Integer(), server_default='0', nullable=False))
    op.create_table('forecast_items',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('group_id', sa.Integer(), nullable=True),
    sa.Column('date', sa.Date(), nullable=False),
    sa.Column('amount_cents', sa.Integer(), nullable=False),
    sa.Column('note', sa.String(length=200), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
    sa.ForeignKeyConstraint(['group_id'], ['account_groups.id'], name='fk_forecast_items_group_id', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('forecast_items', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_forecast_items_group_id'), ['group_id'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('forecast_items', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_forecast_items_group_id'))
    op.drop_table('forecast_items')
    with op.batch_alter_table('account_groups', schema=None) as batch_op:
        batch_op.drop_column('forecast_warning_cents')
    op.execute("DELETE FROM recurring_series WHERE source = 'manual' OR cadence = 'semimonthly'")
    with op.batch_alter_table('recurring_series', schema=None) as batch_op:
        batch_op.drop_constraint('ck_recurring_series_source', type_='check')
        batch_op.drop_constraint('ck_recurring_series_cadence', type_='check')
        batch_op.create_check_constraint('ck_recurring_series_cadence', OLD_CADENCE)
        batch_op.drop_constraint('fk_recurring_series_account_id', type_='foreignkey')
        for col in ('next_date_override', 'cadence_override', 'amount_max_override_cents',
                    'amount_min_override_cents', 'amount_override_cents', 'account_id', 'name',
                    'source', 'anchor_days'):
            batch_op.drop_column(col)
        batch_op.alter_column('cadence', existing_type=sa.String(length=12), type_=sa.String(length=10))
