"""rule suggestions: dismissals and the bank category map (FEAT-0010)

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-10 12:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0013'
down_revision: str | None = '0012'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('rule_suggestion_dismissals',
    sa.Column('match_field', sa.String(length=16), nullable=False),
    sa.Column('match_op', sa.String(length=12), nullable=False),
    sa.Column('match_value', sa.String(length=300), nullable=False),
    sa.Column('dismissed_at', sa.DateTime(), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
    sa.PrimaryKeyConstraint('match_field', 'match_op', 'match_value')
    )
    op.create_table('bank_category_map',
    sa.Column('bank_category', sa.String(length=64), nullable=False),
    sa.Column('category_id', sa.Integer(), nullable=True),
    sa.ForeignKeyConstraint(['category_id'], ['categories.id'], name='fk_bank_category_map_category_id', ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('bank_category')
    )


def downgrade() -> None:
    op.drop_table('bank_category_map')
    op.drop_table('rule_suggestion_dismissals')
