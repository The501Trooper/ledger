"""Recurring series endpoints (spec §7, plan M7)."""

from dataclasses import asdict

from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import select

from ledger.analytics.scope import load_group
from ledger.api.deps import SessionDep
from ledger.api.schemas import (
    RecurringDetailOut,
    RecurringDetectOut,
    RecurringEditIn,
    RecurringListOut,
    RecurringManualIn,
    RecurringSeriesOut,
    RecurringStateIn,
)
from ledger.api.transfers import txn_out
from ledger.models import RecurringMember, Transaction
from ledger.recurring import service
from ledger.recurring.service import RecurringError, RecurringNotFound

router = APIRouter(prefix="/recurring", tags=["recurring"])


def _view(session: SessionDep, series_id: int) -> RecurringSeriesOut:
    for v in service.list_series(session).series:
        if v.id == series_id:
            return RecurringSeriesOut.model_validate(asdict(v))
    raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown series")


@router.get("", response_model=RecurringListOut)
def list_series(session: SessionDep, group_id: int | None = None) -> RecurringListOut:
    service.refresh_if_stale(session)
    members = None
    if group_id is not None:  # FEAT-0016: totals and late_count for that group
        g = load_group(session, group_id)
        if g is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Account group not found")
        members = g.members
    return RecurringListOut.model_validate(asdict(service.list_series(session, members)))


@router.post("/detect", response_model=RecurringDetectOut)
def detect(session: SessionDep) -> RecurringDetectOut:
    r = service.detect_all(session)
    session.commit()
    return RecurringDetectOut.model_validate(asdict(r))


@router.get("/{series_id}", response_model=RecurringDetailOut)
def detail(session: SessionDep, series_id: int) -> RecurringDetailOut:
    service.refresh_if_stale(session)
    view = _view(session, series_id)
    txns = list(
        session.scalars(
            select(Transaction)
            .join(RecurringMember, RecurringMember.transaction_id == Transaction.id)
            .where(RecurringMember.series_id == series_id)
            .order_by(Transaction.posted_date.desc(), Transaction.id.desc())
        )
    )
    return RecurringDetailOut(series=view, members=txn_out(session, txns))


@router.post("/{series_id}/state", response_model=RecurringSeriesOut)
def set_state(session: SessionDep, series_id: int, body: RecurringStateIn) -> RecurringSeriesOut:
    service.refresh_if_stale(session)
    try:
        service.set_state(session, series_id, body.state)
    except RecurringError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    return _view(session, series_id)


def _fail(e: RecurringError) -> HTTPException:
    if isinstance(e, RecurringNotFound):
        return HTTPException(status.HTTP_404_NOT_FOUND, str(e))
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e))


@router.post("", response_model=RecurringSeriesOut, status_code=status.HTTP_201_CREATED)
def add_manual(session: SessionDep, body: RecurringManualIn) -> RecurringSeriesOut:
    """Add a recurring charge or income by hand (FEAT-0009)."""
    try:
        s = service.add_manual(
            session,
            body.name,
            body.account_id,
            body.cadence,
            body.next_date,
            body.amount_cents,
            body.min_cents,
            body.max_cents,
        )
    except RecurringError as e:
        raise _fail(e) from e
    return _view(session, s.id)


@router.patch("/{series_id}", response_model=RecurringSeriesOut)
def edit_series(session: SessionDep, series_id: int, body: RecurringEditIn) -> RecurringSeriesOut:
    """The owner's edits: amount (exact or a range), cadence, next date (FEAT-0009)."""
    service.refresh_if_stale(session)
    try:
        service.edit(session, series_id, body.model_dump(include=body.model_fields_set))
    except RecurringError as e:
        raise _fail(e) from e
    return _view(session, series_id)


@router.post("/{series_id}/reset", response_model=RecurringSeriesOut)
def reset_series(session: SessionDep, series_id: int) -> RecurringSeriesOut:
    try:
        service.reset(session, series_id)
    except RecurringError as e:
        raise _fail(e) from e
    return _view(session, series_id)


@router.delete("/{series_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_manual(session: SessionDep, series_id: int) -> Response:
    try:
        service.delete_manual(session, series_id)
    except RecurringNotFound as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    except RecurringError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    return Response(status_code=status.HTTP_204_NO_CONTENT)
