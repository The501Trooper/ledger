"""account groups and scoped budgets

Revision ID: 0008
Revises: 0007
Create Date: 2026-10-10 18:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0008'
down_revision: str | None = '0007'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('account_groups',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('is_default', sa.Boolean(), server_default='0', nullable=False),
    sa.Column('sort', sa.Integer(), server_default='0', nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('name')
    )
    op.create_index('uq_account_groups_default', 'account_groups', ['is_default'], unique=True,
                    sqlite_where=sa.text('is_default = 1'))
    op.create_table('account_group_members',
    sa.Column('group_id', sa.Integer(), nullable=False),
    sa.Column('account_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['account_id'], ['accounts.id'], name='fk_account_group_members_account_id', ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['group_id'], ['account_groups.id'], name='fk_account_group_members_group_id', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('group_id', 'account_id')
    )
    with op.batch_alter_table('account_group_members', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_account_group_members_account_id'), ['account_id'], unique=False)

    with op.batch_alter_table('budgets', schema=None) as batch_op:
        batch_op.add_column(sa.Column('group_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('moved_to_account_id', sa.Integer(), nullable=True))
        batch_op.alter_column('category_id', existing_type=sa.Integer(), nullable=True)
        batch_op.drop_constraint('uq_budgets_category_month', type_='unique')
        batch_op.create_foreign_key('fk_budgets_group_id', 'account_groups', ['group_id'], ['id'], ondelete='CASCADE')
        batch_op.create_foreign_key('fk_budgets_moved_to_account_id', 'accounts', ['moved_to_account_id'], ['id'], ondelete='CASCADE')
        batch_op.create_check_constraint('ck_budgets_target', '(category_id IS NULL) != (moved_to_account_id IS NULL)')
        batch_op.create_index(batch_op.f('ix_budgets_group_id'), ['group_id'], unique=False)
    op.create_index(
        'uq_budgets_scope_target_month', 'budgets',
        [sa.text('coalesce(group_id, 0)'), sa.text('coalesce(category_id, 0)'),
         sa.text('coalesce(moved_to_account_id, 0)'), 'month'],
        unique=True,
    )


def downgrade() -> None:
    op.execute('DELETE FROM budgets WHERE category_id IS NULL OR group_id IS NOT NULL')
    op.drop_index('uq_budgets_scope_target_month', table_name='budgets')
    with op.batch_alter_table('budgets', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_budgets_group_id'))
        batch_op.drop_constraint('ck_budgets_target', type_='check')
        batch_op.drop_constraint('fk_budgets_moved_to_account_id', type_='foreignkey')
        batch_op.drop_constraint('fk_budgets_group_id', type_='foreignkey')
        batch_op.create_unique_constraint('uq_budgets_category_month', ['category_id', 'month'])
        batch_op.alter_column('category_id', existing_type=sa.Integer(), nullable=False)
        batch_op.drop_column('moved_to_account_id')
        batch_op.drop_column('group_id')
    with op.batch_alter_table('account_group_members', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_account_group_members_account_id'))
    op.drop_table('account_group_members')
    op.drop_index('uq_account_groups_default', table_name='account_groups')
    op.drop_table('account_groups')
