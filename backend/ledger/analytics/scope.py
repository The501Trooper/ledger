"""Account-group scope for the analytics (FEAT-0016).

A group is a set of member accounts (tracked or external). Under a group, a transfer
between two members is internal and never counts; a transfer between a member and a
non-member *crosses* the group boundary and counts as income or spending.
"""

from dataclasses import dataclass

from sqlalchemy import CompoundSelect, func, select, union_all
from sqlalchemy.orm import Session, aliased

from ledger.models import AccountGroup, AccountGroupMember, Transaction, Transfer


@dataclass(frozen=True)
class GroupScope:
    id: int
    name: str
    members: frozenset[int]


def load_group(session: Session, group_id: int) -> GroupScope | None:
    g = session.get(AccountGroup, group_id)
    if g is None:
        return None
    ids = session.scalars(
        select(AccountGroupMember.account_id).where(AccountGroupMember.group_id == g.id)
    )
    return GroupScope(g.id, g.name, frozenset(ids))


def crossing_select(members: frozenset[int]) -> CompoundSelect:
    """(txn_id, other) for transfer sides on a member account whose other side is not a
    member. `other` is the counterpart transaction's account, or the external account of
    a one-sided link."""
    f, t = aliased(Transaction), aliased(Transaction)
    m = sorted(members)
    out_other = func.coalesce(t.account_id, Transfer.external_account_id)
    in_other = func.coalesce(f.account_id, Transfer.external_account_id)
    out_side = (
        select(Transfer.from_txn_id.label("txn_id"), out_other.label("other"))
        .join(f, f.id == Transfer.from_txn_id)
        .outerjoin(t, t.id == Transfer.to_txn_id)
        .where(f.account_id.in_(m), out_other.not_in(m))
    )
    in_side = (
        select(Transfer.to_txn_id.label("txn_id"), in_other.label("other"))
        .join(t, t.id == Transfer.to_txn_id)
        .outerjoin(f, f.id == Transfer.from_txn_id)
        .where(t.account_id.in_(m), in_other.not_in(m))
    )
    return union_all(out_side, in_side)
