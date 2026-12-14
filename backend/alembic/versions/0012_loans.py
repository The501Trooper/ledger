"""loans: liability accounts, valuations, loan parts

Revision ID: 0012
Revises: 0011
Create Date: 2026-10-22 12:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0012'
down_revision: str | None = '0011'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_KINDS = "kind IN ('checking','savings','credit','external')"
NEW_KINDS = "kind IN ('checking','savings','credit','external','liability')"
OLD_METHODS = "method IN ('txn_id','amount_date','external','manual')"
NEW_METHODS = "method IN ('txn_id','amount_date','external','manual','loan')"


def upgrade() -> None:
    with op.batch_alter_table('accounts', schema=None) as batch_op:
        batch_op.add_column(sa.Column('subtype', sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column('original_amount_cents', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('opened_on', sa.Date(), nullable=True))
        batch_op.add_column(sa.Column('interest_rate_bps', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('payment_match_key', sa.String(length=100), nullable=True))
        batch_op.alter_column('last4', existing_type=sa.String(length=4), nullable=True)
        batch_op.drop_constraint('ck_accounts_kind', type_='check')
        batch_op.create_check_constraint('ck_accounts_kind', NEW_KINDS)
    with op.batch_alter_table('transfers', schema=None) as batch_op:
        batch_op.drop_constraint('ck_transfers_method', type_='check')
        batch_op.create_check_constraint('ck_transfers_method', NEW_METHODS)
    op.create_table('account_valuations',
    sa.Column('account_id', sa.Integer(), nullable=False),
    sa.Column('as_of', sa.Date(), nullable=False),
    sa.Column('value_cents', sa.Integer(), nullable=False),
    sa.Column('note', sa.String(length=200), nullable=True),
    sa.ForeignKeyConstraint(['account_id'], ['accounts.id'], name='fk_account_valuations_account_id', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('account_id', 'as_of')
    )
    op.create_table('transaction_loan_parts',
    sa.Column('transaction_id', sa.Integer(), nullable=False),
    sa.Column('principal_cents', sa.Integer(), nullable=False),
    sa.Column('interest_cents', sa.Integer(), nullable=False),
    sa.Column('fees_cents', sa.Integer(), nullable=True),
    sa.ForeignKeyConstraint(['transaction_id'], ['transactions.id'], name='fk_transaction_loan_parts_transaction_id', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('transaction_id')
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT 1 FROM accounts WHERE kind = 'liability' LIMIT 1")).first():
        raise RuntimeError(
            'Cannot downgrade: liability accounts exist. Delete them first; '
            'this migration will not delete data.'
        )
    op.drop_table('transaction_loan_parts')
    op.drop_table('account_valuations')
    op.execute("UPDATE transfers SET method = 'manual' WHERE method = 'loan'")
    with op.batch_alter_table('transfers', schema=None) as batch_op:
        batch_op.drop_constraint('ck_transfers_method', type_='check')
        batch_op.create_check_constraint('ck_transfers_method', OLD_METHODS)
    with op.batch_alter_table('accounts', schema=None) as batch_op:
        batch_op.drop_constraint('ck_accounts_kind', type_='check')
        batch_op.create_check_constraint('ck_accounts_kind', OLD_KINDS)
        batch_op.alter_column('last4', existing_type=sa.String(length=4), nullable=False)
        batch_op.drop_column('payment_match_key')
        batch_op.drop_column('interest_rate_bps')
        batch_op.drop_column('opened_on')
        batch_op.drop_column('original_amount_cents')
        batch_op.drop_column('subtype')
