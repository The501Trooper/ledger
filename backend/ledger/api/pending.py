"""Review › Pending endpoints (FEAT-0012)."""

from collections.abc import Callable
from dataclasses import asdict

from fastapi import APIRouter, HTTPException, status
from sqlalchemy.orm import Session

from ledger.api.deps import SessionDep
from ledger.api.schemas import PendingIdsIn, PendingIdsOut, PendingRowOut
from ledger.review import pending as service
from ledger.review.pending import PendingError

router = APIRouter(prefix="/review/pending", tags=["review"])


@router.get("", response_model=list[PendingRowOut])
def list_pending(session: SessionDep) -> list[PendingRowOut]:
    return [PendingRowOut.model_validate(asdict(r)) for r in service.list_pending(session)]


@router.get("/dismissed", response_model=list[PendingRowOut])
def list_dismissed(session: SessionDep) -> list[PendingRowOut]:
    return [PendingRowOut.model_validate(asdict(r)) for r in service.list_dismissed(session)]


def _act(
    fn: Callable[[Session, list[int]], list[int]], session: Session, body: PendingIdsIn
) -> PendingIdsOut:
    try:
        return PendingIdsOut(ids=fn(session, body.ids))
    except PendingError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e


@router.post("/dismiss", response_model=PendingIdsOut)
def dismiss(session: SessionDep, body: PendingIdsIn) -> PendingIdsOut:
    return _act(service.dismiss, session, body)


@router.post("/restore", response_model=PendingIdsOut)
def restore(session: SessionDep, body: PendingIdsIn) -> PendingIdsOut:
    return _act(service.restore, session, body)


@router.post("/keep", response_model=PendingIdsOut)
def keep(session: SessionDep, body: PendingIdsIn) -> PendingIdsOut:
    return _act(service.keep_waiting, session, body)
