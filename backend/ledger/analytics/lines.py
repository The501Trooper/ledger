"""Line items (FEAT-0007): what every category-based figure counts.

A split charge is one line per part (its amount and category); any other charge is one
line with its own amount and category. Readers join this select on `txn_id` instead of
reading `Transaction.category_id`, so splitting moves money between categories but never
changes a total (sum of lines = sum of charges).
"""

from sqlalchemy import CompoundSelect, exists, select, union_all

from ledger.models import Transaction, TransactionSplit


def lines_select() -> CompoundSelect:
    """(txn_id, amount_cents, category_id) for every transaction."""
    parts = select(
        TransactionSplit.transaction_id.label("txn_id"),
        TransactionSplit.amount_cents.label("amount_cents"),
        TransactionSplit.category_id.label("category_id"),
    )
    whole = select(
        Transaction.id.label("txn_id"),
        Transaction.amount_cents.label("amount_cents"),
        Transaction.category_id.label("category_id"),
    ).where(~exists().where(TransactionSplit.transaction_id == Transaction.id))
    return union_all(parts, whole)
