"""Budget endpoints (spec §7, plan M6). Budgets are per expense category and month, in a
scope: All accounts (no group_id) or an account group, which can also budget money moved
out of it to one account (FEAT-0016). Actuals equal the Spending view's figures."""

from dataclasses import asdict

from fastapi import APIRouter, HTTPException, Query, Response, status

from ledger.analytics import budgets as service
from ledger.analytics.budgets import BudgetError, BudgetNotFound
from ledger.analytics.scope import GroupScope, load_group
from ledger.api.deps import SessionDep
from ledger.api.schemas import (
    BudgetAmountIn,
    BudgetCopyOut,
    BudgetHistoryPointOut,
    BudgetMonthOut,
    BudgetOut,
)

router = APIRouter(prefix="/budgets", tags=["budgets"])


def _bad(e: BudgetError) -> HTTPException:
    if isinstance(e, BudgetNotFound):
        return HTTPException(status.HTTP_404_NOT_FOUND, str(e))
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e))


def _group(session: SessionDep, group_id: int | None) -> GroupScope | None:
    if group_id is None:
        return None
    g = load_group(session, group_id)
    if g is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Account group not found")
    return g


def _scope_args(account_id: int | None, group_id: int | None) -> None:
    if account_id is not None and group_id is not None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Give account_id or group_id, not both"
        )


@router.get("", response_model=BudgetMonthOut)
def budget_month(
    session: SessionDep,
    month: str,
    account_id: int | None = None,
    group_id: int | None = None,
) -> BudgetMonthOut:
    _scope_args(account_id, group_id)
    try:
        m = service.budget_month(session, month, account_id, _group(session, group_id))
    except BudgetError as e:
        raise _bad(e) from e
    return BudgetMonthOut.model_validate(asdict(m))


@router.get("/history", response_model=list[BudgetHistoryPointOut])
def history(
    session: SessionDep,
    end_month: str,
    months: int = Query(12, ge=1, le=120),
    account_id: int | None = None,
    category_id: int | None = None,
    group_id: int | None = None,
) -> list[BudgetHistoryPointOut]:
    _scope_args(account_id, group_id)
    try:
        points = service.history(
            session, end_month, months, account_id, category_id, _group(session, group_id)
        )
    except BudgetError as e:
        raise _bad(e) from e
    return [BudgetHistoryPointOut.model_validate(asdict(p)) for p in points]


def _out(b: object) -> BudgetOut:
    return BudgetOut.model_validate(b, from_attributes=True)


@router.put("/{month}/moved/{account_id}", response_model=BudgetOut)
def set_moved_budget(
    session: SessionDep,
    month: str,
    account_id: int,
    body: BudgetAmountIn,
    group_id: int | None = None,
) -> BudgetOut:
    """Budget money moved out of the group to one account (an allowance)."""
    if group_id is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "A moved-out budget needs a group_id"
        )
    try:
        b = service.set_moved_budget(session, account_id, month, body.amount_cents, group_id)
    except BudgetError as e:
        raise _bad(e) from e
    return _out(b)


@router.delete("/{month}/moved/{account_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_moved_budget(
    session: SessionDep, month: str, account_id: int, group_id: int | None = None
) -> Response:
    if group_id is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "A moved-out budget needs a group_id"
        )
    try:
        found = service.delete_moved_budget(session, account_id, month, group_id)
    except BudgetError as e:
        raise _bad(e) from e
    if not found:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No budget for that account and month")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/{month}/{category_id}", response_model=BudgetOut)
def set_budget(
    session: SessionDep,
    month: str,
    category_id: int,
    body: BudgetAmountIn,
    group_id: int | None = None,
) -> BudgetOut:
    try:
        b = service.set_budget(session, category_id, month, body.amount_cents, group_id)
    except BudgetError as e:
        raise _bad(e) from e
    return _out(b)


@router.delete("/{month}/{category_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_budget(
    session: SessionDep, month: str, category_id: int, group_id: int | None = None
) -> Response:
    try:
        found = service.delete_budget(session, category_id, month, group_id)
    except BudgetError as e:
        raise _bad(e) from e
    if not found:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No budget for that category and month")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{month}/copy-previous", response_model=BudgetCopyOut)
def copy_previous(session: SessionDep, month: str, group_id: int | None = None) -> BudgetCopyOut:
    try:
        return BudgetCopyOut(copied=service.copy_previous(session, month, group_id))
    except BudgetError as e:
        raise _bad(e) from e
