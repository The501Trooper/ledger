"""Analytics endpoints (spec §7). Read-only; every route takes start, end, account_id."""

from dataclasses import asdict, replace
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status

from ledger.analytics import balances as balance_service
from ledger.analytics import service
from ledger.analytics.scope import load_group
from ledger.analytics.service import Filters, Node
from ledger.api.deps import SessionDep
from ledger.api.schemas import (
    BalancesOut,
    BreakdownOut,
    MonthOut,
    NodeOut,
    SummaryOut,
    TrendPointOut,
)

router = APIRouter(prefix="/analytics", tags=["analytics"])


def _range(start: date | None, end: date | None, what: str = "start") -> None:
    if start is not None and end is not None and start > end:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{what} is after end")


def filters(
    session: SessionDep,
    start: date | None = None,
    end: date | None = None,
    account_id: int | None = None,
    group_id: int | None = None,
) -> Filters:
    """The scope: All accounts, one account, or an account group (FEAT-0016)."""
    _range(start, end)
    if group_id is not None and account_id is not None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Give account_id or group_id, not both"
        )
    if group_id is None:
        return Filters(start, end, account_id)
    g = load_group(session, group_id)
    if g is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Account group not found")
    return Filters(start, end, None, g.members, g.name)


FiltersDep = Annotated[Filters, Depends(filters)]


def _summary(s: service.Summary) -> dict[str, object]:
    return {**asdict(s), "net_cents": s.net_cents, "savings_rate": s.savings_rate}


@router.get("/summary", response_model=SummaryOut)
def summary(session: SessionDep, f: FiltersDep) -> SummaryOut:
    return SummaryOut.model_validate(_summary(service.summary(session, f)))


@router.get("/monthly", response_model=list[MonthOut])
def monthly(session: SessionDep, f: FiltersDep) -> list[MonthOut]:
    return [MonthOut.model_validate(_summary(m)) for m in service.monthly(session, f)]


def _node(n: Node) -> NodeOut:
    return NodeOut(
        name=n.name,
        kind=n.kind,
        id=n.id,
        amount_cents=n.amount_cents,
        prev_cents=n.prev_cents,
        count=n.count,
        children=[_node(c) for c in n.children],
    )


@router.get("/spending", response_model=BreakdownOut)
def spending(
    session: SessionDep,
    f: FiltersDep,
    prev_start: date | None = None,
    prev_end: date | None = None,
    top: Annotated[int, Query(ge=1, le=100)] = 15,
) -> BreakdownOut:
    """Group → category → payee breakdown of spending. With prev_start/prev_end, every
    node also carries the previous period's amount (month-vs-month, deltas)."""
    _range(prev_start, prev_end, "prev_start")
    prev = replace(f, start=prev_start, end=prev_end) if prev_start or prev_end else None
    b = service.spending(session, f, prev=prev, top=top)
    return BreakdownOut(
        total_cents=b.total_cents,
        prev_total_cents=b.prev_total_cents,
        count=b.count,
        nodes=[_node(n) for n in b.nodes],
        top_payees=[asdict(p) for p in b.top_payees],
        other_cents=b.other_cents,
        other_count=b.other_count,
        tags=[asdict(t) for t in b.tags],
    )


@router.get("/trend", response_model=list[TrendPointOut])
def trend(session: SessionDep, f: FiltersDep) -> list[TrendPointOut]:
    return [TrendPointOut.model_validate(asdict(p)) for p in service.trend(session, f)]


def _points(points: list[tuple[date, int]]) -> list[dict[str, object]]:
    return [{"date": d, "balance_cents": v} for d, v in points]


@router.get("/balances", response_model=BalancesOut)
def balances(session: SessionDep, f: FiltersDep) -> BalancesOut:
    """Balance series per account and net worth (plan M5). Every posted row counts,
    transfers included; pending rows never do."""
    b = balance_service.balances(session, f.start, f.end, f.account_id, f.members)
    return BalancesOut.model_validate(
        {
            "start": b.start,
            "end": b.end,
            "accounts": [{**asdict(a), "points": _points(a.points)} for a in b.accounts],
            "net_worth": _points(b.net_worth),
            "external": [asdict(e) for e in b.external],
        }
    )
