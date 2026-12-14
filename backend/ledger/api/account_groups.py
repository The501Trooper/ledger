"""Account groups (FEAT-0016): named sets of accounts that scope the analytics."""

from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from ledger.api.deps import SessionDep
from ledger.api.schemas import (
    AccountGroupImpactOut,
    AccountGroupIn,
    AccountGroupOut,
    AccountGroupUpdate,
)
from ledger.models import Account, AccountGroup, AccountGroupMember, Budget

router = APIRouter(prefix="/account-groups", tags=["account-groups"])


def _out(session: Session, g: AccountGroup) -> AccountGroupOut:
    ids = session.scalars(
        select(AccountGroupMember.account_id)
        .where(AccountGroupMember.group_id == g.id)
        .order_by(AccountGroupMember.account_id)
    )
    return AccountGroupOut(
        id=g.id,
        name=g.name,
        is_default=g.is_default,
        sort=g.sort,
        account_ids=list(ids),
        forecast_warning_cents=g.forecast_warning_cents,
    )


def _get(session: Session, group_id: int) -> AccountGroup:
    g = session.get(AccountGroup, group_id)
    if g is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Account group not found")
    return g


def _check_name(session: Session, name: str, group_id: int | None = None) -> None:
    taken = session.scalar(
        select(func.count()).where(
            func.lower(AccountGroup.name) == name.lower(), AccountGroup.id != (group_id or 0)
        )
    )
    if taken:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{name!r} already exists")


def _set_members(session: Session, g: AccountGroup, account_ids: list[int]) -> None:
    ids = set(account_ids)
    known = set(session.scalars(select(Account.id).where(Account.id.in_(ids))))
    if ids - known:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Account {min(ids - known)} not found")
    session.execute(delete(AccountGroupMember).where(AccountGroupMember.group_id == g.id))
    session.add_all(AccountGroupMember(group_id=g.id, account_id=i) for i in sorted(ids))


def _make_default(session: Session, g: AccountGroup) -> None:
    session.execute(update(AccountGroup).where(AccountGroup.id != g.id).values(is_default=False))
    session.flush()  # one default at a time (partial unique index)
    g.is_default = True


@router.get("", response_model=list[AccountGroupOut])
def list_groups(session: SessionDep) -> list[AccountGroupOut]:
    groups = session.scalars(select(AccountGroup).order_by(AccountGroup.sort, AccountGroup.id))
    return [_out(session, g) for g in groups]


@router.post("", response_model=AccountGroupOut, status_code=status.HTTP_201_CREATED)
def create_group(body: AccountGroupIn, session: SessionDep) -> AccountGroupOut:
    _check_name(session, body.name)
    sort = (session.scalar(select(func.max(AccountGroup.sort))) or 0) + 1
    g = AccountGroup(name=body.name, sort=sort, is_default=False)
    session.add(g)
    session.flush()
    _set_members(session, g, body.account_ids)
    if body.is_default:
        _make_default(session, g)
    session.commit()
    return _out(session, g)


@router.patch("/{group_id}", response_model=AccountGroupOut)
def update_group(group_id: int, body: AccountGroupUpdate, session: SessionDep) -> AccountGroupOut:
    g = _get(session, group_id)
    if body.name is not None:
        _check_name(session, body.name, g.id)
        g.name = body.name
    if body.sort is not None:
        g.sort = body.sort
    if body.forecast_warning_cents is not None:
        g.forecast_warning_cents = body.forecast_warning_cents
    if body.account_ids is not None:
        _set_members(session, g, body.account_ids)
    if body.is_default is True:
        _make_default(session, g)
    elif body.is_default is False:
        g.is_default = False
    session.commit()
    return _out(session, g)


@router.get("/{group_id}/impact", response_model=AccountGroupImpactOut)
def group_impact(group_id: int, session: SessionDep) -> AccountGroupImpactOut:
    """What deleting the group removes: its budgets. Transactions are never touched."""
    g = _get(session, group_id)
    n = session.scalar(select(func.count()).select_from(Budget).where(Budget.group_id == g.id))
    return AccountGroupImpactOut(budgets=n or 0)


@router.delete("/{group_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_group(group_id: int, session: SessionDep) -> Response:
    session.delete(_get(session, group_id))  # members and budgets cascade
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
