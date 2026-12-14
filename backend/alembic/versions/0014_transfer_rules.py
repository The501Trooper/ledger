"""transfer rules: match a transfer by the accounts it moves money between (FEAT-0023)

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-12 18:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0014'
down_revision: str | None = '0013'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('rules', schema=None) as batch_op:
        batch_op.add_column(sa.Column('transfer_from_account_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('transfer_to_account_id', sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            'fk_rules_transfer_from_account_id', 'accounts', ['transfer_from_account_id'], ['id'],
            ondelete='CASCADE',
        )
        batch_op.create_foreign_key(
            'fk_rules_transfer_to_account_id', 'accounts', ['transfer_to_account_id'], ['id'],
            ondelete='CASCADE',
        )


def downgrade() -> None:
    with op.batch_alter_table('rules', schema=None) as batch_op:
        batch_op.drop_constraint('fk_rules_transfer_to_account_id', type_='foreignkey')
        batch_op.drop_constraint('fk_rules_transfer_from_account_id', type_='foreignkey')
        batch_op.drop_column('transfer_to_account_id')
        batch_op.drop_column('transfer_from_account_id')
