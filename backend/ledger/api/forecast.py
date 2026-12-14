"""Cash-flow forecast endpoints (FEAT-0009)."""

from dataclasses import asdict
from datetime import date

from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import select

from ledger.analytics.scope import load_group
from ledger.api.deps import SessionDep
from ledger.api.schemas import ForecastItemIn, ForecastItemOut, ForecastOut
from ledger.forecast import service
from ledger.locks import WRITE_LOCK
from ledger.models import AccountGroup, ForecastItem
from ledger.recurring import service as recurring

router = APIRouter(prefix="/forecast", tags=["forecast"])


@router.get("", response_model=ForecastOut)
def get_forecast(
    session: SessionDep,
    days: int = 60,
    group_id: int | None = None,
    account_id: int | None = None,
) -> ForecastOut:
    """The scope's cash balance today and the dated items expected over `days`."""
    if days not in service.HORIZONS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "days must be 30, 60 or 90")
    if group_id is not None and account_id is not None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Give account_id or group_id, not both"
        )
    members = None
    if group_id is not None:
        g = load_group(session, group_id)
        if g is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Account group not found")
        members = g.members
    today = date.today()
    recurring.refresh_if_stale(session)  # relabelling regroups series
    with WRITE_LOCK:  # BUG-0017: the read deletes expired planned items
        service.expire_planned(session, today)
        session.commit()
    f = service.forecast(session, members, account_id, group_id, days, today)
    return ForecastOut.model_validate(asdict(f))


def _item_out(i: ForecastItem) -> ForecastItemOut:
    return ForecastItemOut(
        id=i.id, group_id=i.group_id, date=i.date, amount_cents=i.amount_cents, note=i.note
    )


@router.get("/items", response_model=list[ForecastItemOut])
def list_items(session: SessionDep, group_id: int | None = None) -> list[ForecastItemOut]:
    scope = (
        ForecastItem.group_id.is_(None) if group_id is None else ForecastItem.group_id == group_id
    )
    items = session.scalars(
        select(ForecastItem).where(scope).order_by(ForecastItem.date, ForecastItem.id)
    )
    return [_item_out(i) for i in items]


@router.post("/items", response_model=ForecastItemOut, status_code=status.HTTP_201_CREATED)
def add_item(session: SessionDep, body: ForecastItemIn) -> ForecastItemOut:
    """A planned one-off, e.g. a property tax payment or a known refund."""
    if body.group_id is not None and session.get(AccountGroup, body.group_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Account group not found")
    i = ForecastItem(
        group_id=body.group_id,
        date=body.date,
        amount_cents=body.amount_cents,
        note=body.note.strip(),
    )
    session.add(i)
    session.commit()
    return _item_out(i)


@router.delete("/items/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_item(session: SessionDep, item_id: int) -> Response:
    i = session.get(ForecastItem, item_id)
    if i is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Planned item not found")
    session.delete(i)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
