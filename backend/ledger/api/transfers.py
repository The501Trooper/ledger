from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ledger.api.deps import SessionDep
from ledger.api.schemas import (
    BeforeHistoryOut,
    LinkIn,
    NotTransferIn,
    RematchOut,
    SplitPartOut,
    SuggestionOut,
    TransactionOut,
    TransferMethod,
    TransferOut,
    TransferPatternOut,
    TransferSummaryOut,
    UnpairedOut,
)
from ledger.labels import service as labels
from ledger.models import Transaction, TransactionSplit, TransactionTag, Transfer
from ledger.transfers import service

router = APIRouter(tags=["transfers"])


def txn_out(session: Session, txns: list[Transaction]) -> list[TransactionOut]:
    """TransactionOut with the derived transfer_id / transfer_method and tag ids."""
    ids = [t.id for t in txns]
    info = service.transfer_info(session, ids)
    tags: dict[int, list[int]] = {}
    for txn_id, tag_id in session.execute(
        select(TransactionTag.transaction_id, TransactionTag.tag_id)
        .where(TransactionTag.transaction_id.in_(ids))
        .order_by(TransactionTag.tag_id)
    ):
        tags.setdefault(txn_id, []).append(tag_id)
    parts: dict[int, list[SplitPartOut]] = {}
    for p in session.scalars(
        select(TransactionSplit)
        .where(TransactionSplit.transaction_id.in_(ids))
        .order_by(TransactionSplit.sort, TransactionSplit.id)
    ):
        parts.setdefault(p.transaction_id, []).append(
            SplitPartOut(amount_cents=p.amount_cents, category_id=p.category_id, note=p.note)
        )
    out = []
    for t in txns:
        tid, method = info.get(t.id, (None, None))
        out.append(
            TransactionOut.model_validate(t).model_copy(
                update={
                    "transfer_id": tid,
                    "transfer_method": method,
                    "tag_ids": tags.get(t.id, []),
                    "splits": parts.get(t.id, []),
                }
            )
        )
    return out


def _error(exc: service.TransferError) -> HTTPException:
    code = status.HTTP_404_NOT_FOUND if "not found" in str(exc) else status.HTTP_400_BAD_REQUEST
    return HTTPException(code, str(exc))


def _transfers_out(session: Session, transfers: list[Transfer]) -> list[TransferOut]:
    ids = [i for tr in transfers for i in (tr.from_txn_id, tr.to_txn_id) if i is not None]
    txns = list(session.scalars(select(Transaction).where(Transaction.id.in_(ids))))
    outs = {o.id: o for o in txn_out(session, txns)}

    def side(i: int | None) -> TransactionOut | None:
        return outs.get(i) if i is not None else None

    return [
        TransferOut(
            id=tr.id,
            method=tr.method,
            bank_ref=tr.bank_ref,
            external_account_id=tr.external_account_id,
            from_txn=side(tr.from_txn_id),
            to_txn=side(tr.to_txn_id),
        )
        for tr in transfers
    ]


@router.get("/transfers", response_model=list[TransferOut])
def list_transfers(session: SessionDep, method: TransferMethod | None = None) -> list[TransferOut]:
    stmt = select(Transfer)
    if method is not None:
        stmt = stmt.where(Transfer.method == method)
    result = _transfers_out(session, list(session.scalars(stmt)))

    def newest_first(t: TransferOut) -> tuple[str, int]:
        s = t.from_txn or t.to_txn
        return (s.posted_date.isoformat() if s else "", t.id)

    return sorted(result, key=newest_first, reverse=True)


@router.get("/transfers/summary", response_model=TransferSummaryOut)
def summary(session: SessionDep) -> TransferSummaryOut:
    linked = session.scalar(select(func.count()).select_from(Transfer)) or 0
    rows = service.unpaired(session)
    return TransferSummaryOut(
        linked=linked,
        unpaired=len(rows),
        before_history=[
            BeforeHistoryOut(account_id=a, first_date=d, count=n)
            for a, d, n in service.before_history(session, rows)
        ],
    )


@router.get("/transfers/patterns", response_model=list[TransferPatternOut])
def list_patterns(session: SessionDep) -> list[TransferPatternOut]:
    """Repeating transfers by (from, to, amount), most frequent first (FEAT-0023)."""
    return [
        TransferPatternOut(
            from_account_id=p.src,
            to_account_id=p.dst,
            amount_cents=p.cents,
            count=p.count,
            last_date=p.last,
            rule_id=p.rule_id,
        )
        for p in service.transfer_patterns(session)
    ]


@router.get("/transfers/dismissed", response_model=list[TransactionOut])
def list_dismissed(session: SessionDep) -> list[TransactionOut]:
    return txn_out(session, service.dismissed(session))


@router.get("/transfers/unpaired", response_model=list[UnpairedOut])
def list_unpaired(session: SessionDep) -> list[UnpairedOut]:
    rows = service.unpaired(session)
    result = []
    for t, o in zip(rows, txn_out(session, rows), strict=True):
        sugg = service.suggestions(session, t)
        souts = txn_out(session, [s.txn for s in sugg])
        result.append(
            UnpairedOut(
                txn=o,
                suggestions=[
                    SuggestionOut(txn=so, days=s.days, reason=s.reason, unlinked=s.unlinked)
                    for s, so in zip(sugg, souts, strict=True)
                ],
            )
        )
    return result


@router.post("/transfers", response_model=TransferOut, status_code=status.HTTP_201_CREATED)
def create_link(body: LinkIn, session: SessionDep) -> TransferOut:
    try:
        tr = service.link(session, body.txn_id, body.counterpart_id, body.external_account_id)
    except service.TransferError as exc:
        session.rollback()
        raise _error(exc) from exc
    labels.apply_rules(session)  # transfer rules follow the link (FEAT-0023)
    session.commit()
    return _transfers_out(session, [tr])[0]


@router.delete("/transfers/{transfer_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_link(transfer_id: int, session: SessionDep) -> Response:
    try:
        service.unlink(session, transfer_id)
    except service.TransferError as exc:
        session.rollback()
        raise _error(exc) from exc
    labels.apply_rules(session)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/transfers/rematch", response_model=RematchOut)
def rematch(session: SessionDep) -> RematchOut:
    created = service.rematch(session)
    labels.apply_rules(session)
    session.commit()
    return RematchOut(created=created)


@router.put("/transactions/{txn_id}/not-transfer", response_model=TransactionOut)
def not_transfer(txn_id: int, body: NotTransferIn, session: SessionDep) -> TransactionOut:
    try:
        t = service.set_not_transfer(session, txn_id, body.value)
    except service.TransferError as exc:
        session.rollback()
        raise _error(exc) from exc
    labels.apply_rules(session)
    session.commit()
    return txn_out(session, [t])[0]
