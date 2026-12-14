"""transfer rejections

Revision ID: 0007
Revises: 0006
Create Date: 2026-10-10 12:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0007'
down_revision: str | None = '0006'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('transfer_rejections',
    sa.Column('txn_a_id', sa.Integer(), nullable=False),
    sa.Column('txn_b_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['txn_a_id'], ['transactions.id'], name='fk_transfer_rejections_txn_a_id', ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['txn_b_id'], ['transactions.id'], name='fk_transfer_rejections_txn_b_id', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('txn_a_id', 'txn_b_id'),
    sa.CheckConstraint('txn_a_id < txn_b_id', name='ck_transfer_rejections_order')
    )
    with op.batch_alter_table('transfer_rejections', schema=None) as batch_op:
        batch_op.create_index('ix_transfer_rejections_txn_b_id', ['txn_b_id'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('transfer_rejections', schema=None) as batch_op:
        batch_op.drop_index('ix_transfer_rejections_txn_b_id')
    op.drop_table('transfer_rejections')
