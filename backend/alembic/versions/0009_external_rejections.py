"""external transfer rejections, budgets moved-to index

Revision ID: 0009
Revises: 0008
Create Date: 2026-10-10 21:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0009'
down_revision: str | None = '0008'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('transfer_external_rejections',
    sa.Column('txn_id', sa.Integer(), nullable=False),
    sa.Column('account_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['account_id'], ['accounts.id'], name='fk_transfer_ext_rej_account_id', ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['txn_id'], ['transactions.id'], name='fk_transfer_ext_rej_txn_id', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('txn_id', 'account_id')
    )
    with op.batch_alter_table('budgets', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_budgets_moved_to_account_id'), ['moved_to_account_id'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('budgets', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_budgets_moved_to_account_id'))
    op.drop_table('transfer_external_rejections')
