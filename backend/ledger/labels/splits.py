"""Split a charge into parts with their own amount, category and note (FEAT-0007).

A split charge's own category is cleared (the parts carry the categories) and it becomes
reviewed, so rules never relabel it. Callers commit.
"""

from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ledger.models import Category, Transaction, TransactionSplit
from ledger.transfers.service import linked_ids


class SplitError(ValueError):
    pass


class SplitNotFound(SplitError):
    pass


@dataclass(frozen=True)
class Part:
    amount_cents: int
    category_id: int | None
    note: str = ""


def _txn(session: Session, txn_id: int) -> Transaction:
    t = session.get(Transaction, txn_id)
    if t is None:
        raise SplitNotFound("Transaction not found")
    return t


def set_splits(session: Session, txn_id: int, parts: list[Part]) -> Transaction:
    t = _txn(session, txn_id)
    if t.status != "posted":
        raise SplitError("A pending charge can't be split; wait until it posts")
    if t.id in linked_ids(session):
        raise SplitError("A transfer can't be split")
    if len(parts) < 2:
        raise SplitError("A split needs at least two parts")
    if any(p.amount_cents == 0 for p in parts):
        raise SplitError("A part can't be zero")
    if any((p.amount_cents > 0) != (t.amount_cents > 0) for p in parts):
        raise SplitError("Every part must have the charge's sign")
    if sum(p.amount_cents for p in parts) != t.amount_cents:
        raise SplitError("The parts must add up to the charge")
    cats = {p.category_id for p in parts if p.category_id is not None}
    known = set(session.scalars(select(Category.id).where(Category.id.in_(cats))))
    if cats - known:
        raise SplitNotFound(f"Category {min(cats - known)} not found")
    session.execute(delete(TransactionSplit).where(TransactionSplit.transaction_id == t.id))
    session.add_all(
        TransactionSplit(
            transaction_id=t.id,
            amount_cents=p.amount_cents,
            category_id=p.category_id,
            note=p.note.strip(),
            sort=i,
        )
        for i, p in enumerate(parts)
    )
    t.category_id = None
    t.label_state = "reviewed"
    t.rule_id = None
    session.flush()
    return t


def unsplit(session: Session, txn_id: int) -> Transaction:
    """Remove the parts; the charge takes the largest part's category."""
    t = _txn(session, txn_id)
    parts = list(
        session.scalars(
            select(TransactionSplit)
            .where(TransactionSplit.transaction_id == t.id)
            .order_by(TransactionSplit.sort, TransactionSplit.id)
        )
    )
    if not parts:
        raise SplitNotFound("This charge isn't split")
    largest = max(parts, key=lambda p: abs(p.amount_cents))  # first on a tie
    t.category_id = largest.category_id
    session.execute(delete(TransactionSplit).where(TransactionSplit.transaction_id == t.id))
    session.flush()
    return t


def split_ids(session: Session, ids: list[int]) -> set[int]:
    return set(
        session.scalars(
            select(TransactionSplit.transaction_id).where(TransactionSplit.transaction_id.in_(ids))
        )
    )
