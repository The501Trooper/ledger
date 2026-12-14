"""rename the loan HTML parser to html_loan

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-14 10:00:00
"""
from collections.abc import Sequence

from alembic import op


revision: str = '0015'
down_revision: str | None = '0014'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KNOWN = "('chase_bank', 'chase_card', 'html_loan')"


def upgrade() -> None:
    # The loan parser's earlier name was the only other one ever used.
    op.execute(f"UPDATE imports SET parser = 'html_loan' WHERE parser NOT IN {_KNOWN}")


def downgrade() -> None:
    pass  # the old name is not kept; html_loan stays readable
