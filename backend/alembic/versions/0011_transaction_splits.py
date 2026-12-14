"""transaction splits

Revision ID: 0011
Revises: 0010
Create Date: 2026-10-11 20:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0011'
down_revision: str | None = '0010'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('transaction_splits',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('transaction_id', sa.Integer(), nullable=False),
    sa.Column('amount_cents', sa.Integer(), nullable=False),
    sa.Column('category_id', sa.Integer(), nullable=True),
    sa.Column('note', sa.String(length=200), server_default='', nullable=False),
    sa.Column('sort', sa.Integer(), server_default='0', nullable=False),
    sa.CheckConstraint('amount_cents != 0', name='ck_transaction_splits_amount'),
    sa.ForeignKeyConstraint(['category_id'], ['categories.id'], name='fk_transaction_splits_category_id', ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['transaction_id'], ['transactions.id'], name='fk_transaction_splits_transaction_id', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('transaction_splits', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_transaction_splits_transaction_id'), ['transaction_id'], unique=False)


def downgrade() -> None:
    # Unsplit first: the largest part's category goes back on the charge.
    op.execute("""
        UPDATE transactions SET category_id = (
            SELECT s.category_id FROM transaction_splits s WHERE s.transaction_id = transactions.id
            ORDER BY abs(s.amount_cents) DESC, s.sort LIMIT 1)
        WHERE id IN (SELECT transaction_id FROM transaction_splits)
    """)
    with op.batch_alter_table('transaction_splits', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_transaction_splits_transaction_id'))
    op.drop_table('transaction_splits')
