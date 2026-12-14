from datetime import date, timedelta

from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ledger.api.deps import SessionDep
from ledger.api.schemas import (
    AccountIn,
    AccountOut,
    AccountUpdate,
    CoverageOut,
    DateRangeOut,
    MatchPreviewOut,
    ValuationIn,
    ValuationOut,
)
from ledger.ingest.coverage import DateRange, gaps_between, merge_ranges
from ledger.ingest.planner import PENDING_WINDOW_DAYS
from ledger.labels import service as labels
from ledger.models import Account, AccountValuation, Import
from ledger.normalize import normalize_match_key
from ledger.transfers import service as transfers

router = APIRouter(prefix="/accounts", tags=["accounts"])
LOAN_FIELDS = {
    "subtype",
    "original_amount_cents",
    "opened_on",
    "interest_rate_bps",
    "payment_match_key",
}
NULLABLE_FIELDS = {"opening_balance_date"} | LOAN_FIELDS
PREVIEW_SAMPLES = 3


@router.get("", response_model=list[AccountOut])
def list_accounts(session: SessionDep) -> list[Account]:
    return list(session.scalars(select(Account).order_by(Account.kind, Account.name)))


@router.post("", response_model=AccountOut, status_code=status.HTTP_201_CREATED)
def create_account(body: AccountIn, session: SessionDep) -> Account:
    if (
        body.last4 is not None
        and session.scalar(select(Account.id).where(Account.last4 == body.last4)) is not None
    ):
        raise HTTPException(status.HTTP_409_CONFLICT, f"Account ...{body.last4} already exists")
    acct = Account(**body.model_dump(), is_tracked=body.kind != "external")
    session.add(acct)
    session.commit()
    return acct


@router.get("/coverage", response_model=list[CoverageOut])
def coverage(session: SessionDep) -> list[CoverageOut]:
    accounts = session.scalars(
        select(Account).where(Account.kind != "external").order_by(Account.last4)
    ).all()
    out: list[CoverageOut] = []
    for acct in accounts:
        ranges = [
            DateRange(start, end)
            for start, end in session.execute(
                select(Import.min_date, Import.max_date).where(Import.account_id == acct.id)
            )
            if start is not None and end is not None
        ]
        merged = merge_ranges(ranges)
        out.append(
            CoverageOut(
                account_id=acct.id,
                ranges=[DateRangeOut(start=r.start, end=r.end) for r in merged],
                gaps=[DateRangeOut(start=g.start, end=g.end) for g in gaps_between(merged)],
                # Start the next export a pending window early so late postings are
                # caught (FEAT-0011).
                next_export_from=(
                    merged[-1].end - timedelta(days=PENDING_WINDOW_DAYS) if merged else None
                ),
            )
        )
    return out


def _liability(session: Session, account_id: int) -> Account:
    acct = session.get(Account, account_id)
    if acct is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Account not found")
    if acct.kind != "liability":
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Values can only be entered for liability accounts",
        )
    return acct


@router.patch("/{account_id}", response_model=AccountOut)
def update_account(account_id: int, body: AccountUpdate, session: SessionDep) -> Account:
    acct = session.get(Account, account_id)
    if acct is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Account not found")
    changes = body.model_dump(exclude_unset=True)
    kind = changes.get("kind") or acct.kind
    if kind != "liability" and any(changes.get(f) is not None for f in LOAN_FIELDS):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Loan details are only for liability accounts"
        )
    if kind != "liability" and acct.last4 is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "An account without a card number is a loan"
        )
    rematch = False
    for key, value in changes.items():
        if value is None and key not in NULLABLE_FIELDS:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{key} cannot be null")
        if key in ("payment_match_key", "archived") and getattr(acct, key) != value:
            rematch = True
        setattr(acct, key, value)
    acct.is_tracked = acct.kind != "external"
    session.flush()
    if rematch:
        transfers.rematch(session)
        labels.apply_rules(session)  # transfer rules follow the links (FEAT-0023)
    session.commit()
    return acct


@router.get("/{account_id}/match-preview", response_model=MatchPreviewOut)
def match_preview(account_id: int, key: str, session: SessionDep) -> MatchPreviewOut:
    """How many checking-side payments a match key would pick up (FEAT-0018)."""
    if session.get(Account, account_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Account not found")
    norm = normalize_match_key(key)
    if len(norm) < 4:
        return MatchPreviewOut(count=0, samples=[])
    # Exactly what saving the key would link, plus what this loan already has.
    hits = transfers.loan_key_rows(session, account_id, norm)
    samples: list[str] = []
    for t in hits:
        if t.raw_description not in samples:
            samples.append(t.raw_description)
    return MatchPreviewOut(count=len(hits), samples=samples[:PREVIEW_SAMPLES])


@router.get("/{account_id}/valuations", response_model=list[ValuationOut])
def list_valuations(account_id: int, session: SessionDep) -> list[AccountValuation]:
    _liability(session, account_id)
    return list(
        session.scalars(
            select(AccountValuation)
            .where(AccountValuation.account_id == account_id)
            .order_by(AccountValuation.as_of)
        )
    )


@router.put("/{account_id}/valuations", response_model=ValuationOut)
def put_valuation(account_id: int, body: ValuationIn, session: SessionDep) -> AccountValuation:
    _liability(session, account_id)
    row = session.get(AccountValuation, (account_id, body.as_of))
    if row is None:
        row = AccountValuation(account_id=account_id, as_of=body.as_of)
        session.add(row)
    row.value_cents = body.value_cents
    row.note = body.note
    session.commit()
    return row


@router.delete("/{account_id}/valuations/{as_of}", status_code=status.HTTP_204_NO_CONTENT)
def delete_valuation(account_id: int, as_of: date, session: SessionDep) -> Response:
    _liability(session, account_id)
    row = session.get(AccountValuation, (account_id, as_of))
    if row is not None:
        session.delete(row)
        session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
