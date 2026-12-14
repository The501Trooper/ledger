from fastapi import APIRouter, HTTPException, status

from ledger.api.deps import SessionDep
from ledger.api.schemas import LoanOut
from ledger.loans import service

router = APIRouter(prefix="/loans", tags=["loans"])


@router.get("/{account_id}", response_model=LoanOut)
def get_loan(account_id: int, session: SessionDep) -> service.LoanProgress:
    progress = service.loan_progress(session, account_id)
    if progress is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not a liability account")
    return progress
