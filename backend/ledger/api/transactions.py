from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import ColumnElement, and_, case, func, literal, not_, or_, select
from sqlalchemy.orm import InstrumentedAttribute
from sqlalchemy.sql.elements import UnaryExpression
from sqlalchemy.sql.selectable import Subquery

from ledger.analytics.scope import crossing_select, load_group
from ledger.analytics.service import kind_expr, liability_ids_select, lines
from ledger.api.deps import SessionDep
from ledger.api.schemas import (
    MAX_BULK_IDS,
    LabelState,
    NoteIn,
    SplitIn,
    TotalsOut,
    TransactionOut,
    TransactionPage,
)
from ledger.api.transfers import txn_out
from ledger.labels import service as labels
from ledger.labels import splits
from ledger.models import (
    Category,
    CategoryGroup,
    Payee,
    RecurringMember,
    Transaction,
    TransactionTag,
    Transfer,
)
from ledger.recurring import service as recurring

router = APIRouter(prefix="/transactions", tags=["transactions"])


def escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def in_transfer() -> ColumnElement[bool]:
    """True for rows that are a side of a transfer (spec invariant 3)."""
    linked = (
        select(Transfer.from_txn_id)
        .where(Transfer.from_txn_id.is_not(None))
        .union(select(Transfer.to_txn_id).where(Transfer.to_txn_id.is_not(None)))
    )
    return Transaction.id.in_(linked)


ALL_IDS_CAP = MAX_BULK_IDS  # select-all never exceeds what bulk actions accept (FEAT-0013)

SORTS = {
    "date": (Transaction.posted_date,),
    "amount": (Transaction.amount_cents,),
    "description": (Transaction.raw_description,),
    "payee": (Payee.name,),
}


@router.get("", response_model=TransactionPage)
def list_transactions(
    session: SessionDep,
    account_id: int | None = None,
    start: date | None = None,
    end: date | None = None,
    q: str | None = None,
    status: Literal["pending", "posted"] | None = None,
    label_state: LabelState | None = None,
    category_id: int | None = None,
    category_group_id: int | None = None,
    uncategorized: bool | None = None,
    payee_id: int | None = None,
    no_payee: bool | None = None,
    kind: Literal["income", "spending"] | None = None,
    tag_id: int | None = None,
    amount_min: int | None = None,
    amount_max: int | None = None,
    normalized_key: str | None = None,
    recurring_series_id: int | None = None,
    transfer: bool | None = None,
    group_id: int | None = None,
    moved_to_account_id: int | None = None,
    moved: bool | None = None,
    sort: Literal["date", "amount", "description", "payee"] = "date",
    dir: Literal["asc", "desc"] = "desc",
    sort2: Literal["date", "amount", "description", "payee"] | None = None,
    dir2: Literal["asc", "desc"] = "asc",
    with_ids: bool = False,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> TransactionPage:
    conds: list[ColumnElement[bool]] = [Transaction.dismissed_at.is_(None)]  # FEAT-0012
    if group_id is not None and account_id is not None:
        raise HTTPException(status_code=422, detail="Give account_id or group_id, not both")
    if (moved_to_account_id is not None or moved is not None) and group_id is None:
        raise HTTPException(status_code=422, detail="moved filters need a group_id")
    # Under an account group (FEAT-0016): the rows counted in it. Transfers crossing its
    # boundary count (by sign); transfers inside it never do, whatever `transfer` says.
    crossing: ColumnElement[bool] | None = None
    if group_id is not None:
        g = load_group(session, group_id)
        if g is None:
            raise HTTPException(status_code=404, detail="Account group not found")
        c = crossing_select(g.members).subquery()
        crossing = Transaction.id.in_(select(c.c.txn_id))
        conds += [
            Transaction.account_id.in_(sorted(g.members)),
            or_(not_(in_transfer()), crossing),
        ]
        # Money moved counts only as moved, never under its labels: a drill on a category,
        # payee, merchant or tag leaves crossing rows out, as the analytics do.
        labelled = any(
            v is not None
            for v in (
                category_id,
                category_group_id,
                uncategorized,
                payee_id,
                normalized_key,
                tag_id,
            )
        )
        if moved is None and labelled:
            moved = False
        if moved is not None:  # only (or no) money moved in or out of the group
            conds.append(crossing if moved else not_(crossing))
        if moved_to_account_id is not None:
            conds.append(
                Transaction.id.in_(select(c.c.txn_id).where(c.c.other == moved_to_account_id))
            )
        transfer = None
    if account_id is not None:
        conds.append(Transaction.account_id == account_id)
    if start is not None:
        conds.append(Transaction.posted_date >= start)
    if end is not None:
        conds.append(Transaction.posted_date <= end)
    if q:
        like = f"%{escape_like(q)}%"
        conds.append(
            or_(
                Transaction.raw_description.ilike(like, escape="\\"),
                Transaction.note.ilike(like, escape="\\"),
                Payee.name.ilike(like, escape="\\"),
            )
        )
    if status is not None:
        conds.append(Transaction.status == status)
    if label_state is not None:
        conds.append(Transaction.label_state == label_state)
    # Category filters work on line items (FEAT-0007): a split charge is listed when a part
    # matches, and the footer counts only the matching parts.
    ln = lines()
    lconds: list[ColumnElement[bool]] = []
    if category_id is not None:
        lconds.append(ln.c.category_id == category_id)
    if category_group_id is not None:
        lconds.append(
            ln.c.category_id.in_(select(Category.id).where(Category.group_id == category_group_id))
        )
    if uncategorized is not None:
        none = and_(ln.c.category_id.is_(None), not_(in_transfer()))
        lconds.append(none if uncategorized else not_(none))
    if payee_id is not None:
        conds.append(Transaction.payee_id == payee_id)
    if no_payee is not None:
        conds.append(
            Transaction.payee_id.is_(None) if no_payee else Transaction.payee_id.is_not(None)
        )
    if kind is not None:  # analytics drill-downs: only the rows behind an income/spending figure
        lconds.append(_kind(crossing, ln.c.amount_cents) == kind)
    if tag_id is not None:
        conds.append(
            Transaction.id.in_(
                select(TransactionTag.transaction_id).where(TransactionTag.tag_id == tag_id)
            )
        )
    if amount_min is not None:
        conds.append(Transaction.amount_cents >= amount_min)
    if amount_max is not None:
        conds.append(Transaction.amount_cents <= amount_max)
    if normalized_key is not None:
        conds.append(Transaction.normalized_key == normalized_key)
    if recurring_series_id is not None:
        recurring.refresh_if_stale(session)  # a deep link right after relabelling
        conds.append(
            Transaction.id.in_(
                select(RecurringMember.transaction_id).where(
                    RecurringMember.series_id == recurring_series_id
                )
            )
        )
    if transfer is not None:
        conds.append(in_transfer() if transfer else not_(in_transfer()))

    if lconds:
        line_cat = Category.__table__.alias("line_cat")
        line_grp = CategoryGroup.__table__.alias("line_grp")
        matching = (
            select(ln.c.txn_id)
            .select_from(ln)
            .join(Transaction, Transaction.id == ln.c.txn_id)
            .outerjoin(line_cat, line_cat.c.id == ln.c.category_id)
            .outerjoin(line_grp, line_grp.c.id == line_cat.c.group_id)
            .where(*_line_tables(lconds, line_cat, line_grp))
            .correlate(None)
        )
        conds.append(Transaction.id.in_(matching))
    base = (
        select(Transaction)
        .outerjoin(Payee, Payee.id == Transaction.payee_id)
        .outerjoin(Category, Category.id == Transaction.category_id)
        .outerjoin(CategoryGroup, CategoryGroup.id == Category.group_id)
        .where(*conds)
    )
    order: list[UnaryExpression[object]] = [
        (c.asc() if dir == "asc" else c.desc()) for c in SORTS[sort]
    ]
    if sort2 is not None and sort2 != sort:  # ⇧-click secondary sort (FEAT-0013)
        order += [(c.asc() if dir2 == "asc" else c.desc()) for c in SORTS[sort2]]
    tiebreak = Transaction.id.asc() if dir == "asc" else Transaction.id.desc()
    rows = session.scalars(
        base.order_by(*order, Transaction.posted_date.desc(), tiebreak).limit(limit).offset(offset)
    ).all()
    totals = _totals(session, conds, crossing, ln, lconds)
    # Beyond the cap the ids would be an arbitrary subset; report that instead.
    capped = with_ids and totals.count > ALL_IDS_CAP
    all_ids = (
        list(session.scalars(base.with_only_columns(Transaction.id)))
        if with_ids and not capped
        else None
    )
    return TransactionPage(
        items=txn_out(session, list(rows)),
        total=totals.count,
        totals=totals,
        all_ids=all_ids,
        all_ids_capped=capped,
    )


def _kind(
    crossing: ColumnElement[bool] | None, amount: ColumnElement[int] | None = None
) -> ColumnElement[str]:
    """kind_expr() (of a line item when `amount` is given, FEAT-0007), except that under a
    group a crossing transfer is income or spending by its sign (FEAT-0016)."""
    if crossing is None:
        return kind_expr(amount)
    by_sign = case((Transaction.amount_cents > 0, "income"), else_="spending")
    return case((crossing, by_sign), else_=kind_expr(amount))


def _line_tables(conds: list[ColumnElement[bool]], cat, grp):  # type: ignore[no-untyped-def]
    """The line conditions rewritten onto the aliases of the matching-rows subquery."""
    from sqlalchemy.sql.util import ClauseAdapter

    adapter = ClauseAdapter(cat).chain(ClauseAdapter(grp))
    return [adapter.traverse(c) for c in conds]


def _totals(
    session: SessionDep,
    conds: list[ColumnElement[bool]],
    crossing: ColumnElement[bool] | None,
    ln: Subquery,
    lconds: list[ColumnElement[bool]],
) -> TotalsOut:
    """Footer sums over the matching line items (a split charge counts only its matching
    parts, FEAT-0007); the row count stays per charge."""
    # A transfer side counts only under a group, when it crosses the group's boundary.
    xfer = in_transfer() if crossing is None else and_(in_transfer(), not_(crossing))
    # Rows on a liability account are listed but never summed (FEAT-0018).
    live = Transaction.account_id.not_in(liability_ids_select())
    counted = and_(Transaction.status == "posted", not_(xfer), live)
    xfer = and_(xfer, live)
    amount = ln.c.amount_cents
    kind = _kind(crossing, amount)  # same income/spending split as the analytics pages

    def total(
        cond: ColumnElement[bool], value: ColumnElement[int] | InstrumentedAttribute[int]
    ) -> ColumnElement[int]:
        return func.coalesce(func.sum(case((cond, value), else_=0)), 0)

    row = session.execute(
        select(
            func.count(func.distinct(Transaction.id)),
            total(and_(Transaction.status == "pending", live), literal(1)),
            total(and_(Transaction.status == "pending", live), amount),
            total(xfer, literal(1)),
            total(and_(counted, kind == "income"), amount),
            total(and_(counted, kind == "spending"), amount),
            total(and_(xfer, amount < 0), -amount),
        )
        .select_from(Transaction)
        .join(ln, ln.c.txn_id == Transaction.id)
        .outerjoin(Payee, Payee.id == Transaction.payee_id)
        .outerjoin(Category, Category.id == ln.c.category_id)
        .outerjoin(CategoryGroup, CategoryGroup.id == Category.group_id)
        .where(*conds, *lconds)
    ).one()
    count, pending, pending_sum, xfer_rows, income, spending, moved = (int(x) for x in row)
    return TotalsOut(
        count=count,
        pending_count=pending,
        pending_cents=pending_sum,
        transfers_count=xfer_rows,
        income_cents=income,
        spending_cents=spending,
        transfers_cents=moved,
        net_cents=income + spending,
    )


@router.put("/{txn_id}/note", response_model=TransactionOut)
def set_note(txn_id: int, body: NoteIn, session: SessionDep) -> TransactionOut:
    try:
        t = labels.set_note(session, txn_id, body.note)
    except labels.LabelError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    session.commit()
    [out] = txn_out(session, [t])
    return out


@router.put("/{txn_id}/splits", response_model=TransactionOut)
def put_splits(txn_id: int, body: SplitIn, session: SessionDep) -> TransactionOut:
    """Split a charge into parts (FEAT-0007), replacing any existing parts."""
    try:
        t = splits.set_splits(
            session,
            txn_id,
            [splits.Part(p.amount_cents, p.category_id, p.note) for p in body.parts],
        )
    except splits.SplitNotFound as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except splits.SplitError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    session.commit()
    return txn_out(session, [t])[0]


@router.delete("/{txn_id}/splits", response_model=TransactionOut)
def delete_splits(txn_id: int, session: SessionDep) -> TransactionOut:
    """Unsplit: the charge takes its largest part's category."""
    try:
        t = splits.unsplit(session, txn_id)
    except splits.SplitNotFound as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    session.commit()
    return txn_out(session, [t])[0]
