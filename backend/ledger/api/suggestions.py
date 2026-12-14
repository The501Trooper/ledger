"""Rule suggestions and the bank category map (FEAT-0010)."""

from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ledger.api.deps import SessionDep
from ledger.api.schemas import (
    BankCategoryIn,
    BankCategoryOut,
    KnownApplyIn,
    KnownApplyOut,
    KnownUndoIn,
    RuleSuggestionOut,
    SuggestionAcceptIn,
    SuggestionAcceptOut,
    SuggestionMatch,
    SuggestionUndoIn,
)
from ledger.labels import service, suggest
from ledger.models import (
    BankCategoryMap,
    Category,
    Payee,
    Rule,
    RuleSuggestionDismissal,
    Transaction,
)

router = APIRouter(tags=["rules"])


def suggestion_out(s: suggest.Suggestion) -> RuleSuggestionOut:
    return RuleSuggestionOut(
        match_field="normalized_key",
        match_op="equals" if s.match_op == "equals" else "starts_with",
        match_value=s.match_value,
        payee_id=s.payee_id,
        payee_name=s.payee_name,
        category_id=s.category_id,
        source=s.source,
        reason=s.reason,
        count=s.count,
        sum_cents=s.sum_cents,
        keys=s.keys,
        reviewed_different=s.reviewed_different,
    )


@router.get("/rules/suggestions", response_model=list[RuleSuggestionOut])
def list_suggestions(session: SessionDep) -> list[RuleSuggestionOut]:
    """Proposed rules, most rows first. Recomputed on every read."""
    return [suggestion_out(s) for s in suggest.load(session)]


def _payee(session: Session, body: SuggestionAcceptIn) -> tuple[int | None, int | None]:
    """(payee to set, payee created here). A new name reuses a payee of that name."""
    if body.payee_id is not None:
        if session.get(Payee, body.payee_id) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"Payee {body.payee_id} not found")
        return body.payee_id, None
    name = (body.payee_name or "").strip()
    if not name:
        return None, None
    existing = session.scalar(select(Payee).where(func.lower(Payee.name) == name.lower()))
    if existing is not None:
        return existing.id, None
    p = Payee(name=name)
    session.add(p)
    session.flush()
    return p.id, p.id


@router.post("/rules/suggestions/accept", response_model=SuggestionAcceptOut)
def accept(body: SuggestionAcceptIn, session: SessionDep) -> SuggestionAcceptOut:
    """Create the suggested rule (after every other rule) and apply it now."""
    if body.category_id is not None and session.get(Category, body.category_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Category {body.category_id} not found")
    payee_id, created = _payee(session, body)
    if payee_id is None and body.category_id is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "A rule needs a payee or a category"
        )
    priority = (session.scalar(select(func.max(Rule.priority))) or 0) + 1
    payee = session.get(Payee, payee_id) if payee_id is not None else None
    name = payee.name if payee is not None else None
    rule = Rule(
        name=(name or body.match_value)[:100],
        priority=priority,
        enabled=True,
        match_field=body.match_field,
        match_op=body.match_op,
        match_value=body.match_value,
        set_payee_id=payee_id,
        set_category_id=body.category_id,
        add_tag_ids=[],
    )
    session.add(rule)
    session.flush()
    changed = service.apply_rules(session)
    session.commit()
    return SuggestionAcceptOut(rule_id=rule.id, created_payee_id=created, changed=changed)


@router.post("/rules/suggestions/undo", status_code=status.HTTP_204_NO_CONTENT)
def undo(body: SuggestionUndoIn, session: SessionDep) -> Response:
    """Undo an accept: delete its rule (its rows go back to unprocessed or the next
    matching rule) and the payee it created, if nothing else uses that payee now."""
    rule = session.get(Rule, body.rule_id)
    if rule is not None:
        session.delete(rule)
        session.flush()
        service.apply_rules(session)
    p = session.get(Payee, body.created_payee_id) if body.created_payee_id is not None else None
    if p is not None:
        used = session.scalar(
            select(func.count()).select_from(Transaction).where(Transaction.payee_id == p.id)
        )
        in_rules = session.scalar(
            select(func.count()).select_from(Rule).where(Rule.set_payee_id == p.id)
        )
        if not used and not in_rules:
            session.delete(p)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/review/known/apply", response_model=KnownApplyOut)
def apply_known(body: KnownApplyIn, session: SessionDep) -> KnownApplyOut:
    """Review › Groups "Seen before" (FEAT-0022): for each merchant key whose reviewed rows
    all carry one label, add a rule `key equals …` setting that label (after every other
    rule) and apply them. The label is re-read here, not taken from the client."""
    keys = list(dict.fromkeys(body.keys))
    waiting = set(
        session.scalars(
            select(Transaction.normalized_key).where(
                Transaction.normalized_key.in_(keys),
                Transaction.label_state == "unprocessed",
                Transaction.dismissed_at.is_(None),
            )
        )
    )
    history = service.history_labels(session, keys)
    priority = session.scalar(select(func.max(Rule.priority))) or 0
    rules: list[Rule] = []
    skipped: list[str] = []
    for key in keys:
        label = service.known_label(*history[key]) if key in history else None
        if label is None or key not in waiting:
            skipped.append(key)
            continue
        payee_id, category_id = label
        payee = session.get(Payee, payee_id) if payee_id is not None else None
        priority += 1
        rule = Rule(
            name=(payee.name if payee is not None else key)[:100],
            priority=priority,
            enabled=True,
            match_field="normalized_key",
            match_op="equals",
            match_value=key,
            set_payee_id=payee_id,
            set_category_id=category_id,
            add_tag_ids=[],
        )
        session.add(rule)
        rules.append(rule)
    session.flush()
    changed = service.apply_rules(session) if rules else 0
    session.commit()
    return KnownApplyOut(rule_ids=[r.id for r in rules], changed=changed, skipped=skipped)


@router.post("/review/known/undo", status_code=status.HTTP_204_NO_CONTENT)
def undo_known(body: KnownUndoIn, session: SessionDep) -> Response:
    """Delete the rules a "Seen before" apply made; their rows go back to unprocessed."""
    for rule in session.scalars(select(Rule).where(Rule.id.in_(body.rule_ids))):
        session.delete(rule)
    session.flush()
    service.apply_rules(session)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/rules/suggestions/dismiss", status_code=status.HTTP_204_NO_CONTENT)
def dismiss(body: SuggestionMatch, session: SessionDep) -> Response:
    """Never suggest this match again."""
    key = (body.match_field, body.match_op, body.match_value.upper())
    if session.get(RuleSuggestionDismissal, key) is None:
        session.add(
            RuleSuggestionDismissal(match_field=key[0], match_op=key[1], match_value=key[2])
        )
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/rules/suggestions/dismissed", status_code=status.HTTP_204_NO_CONTENT)
def clear_dismissed(session: SessionDep) -> Response:
    """Bring every dismissed suggestion back."""
    for d in session.scalars(select(RuleSuggestionDismissal)):
        session.delete(d)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/bank-categories", response_model=list[BankCategoryOut])
def bank_categories(session: SessionDep) -> list[BankCategoryOut]:
    """Every bank category in the data (Chase card exports), with its mapping."""
    maps = {m.bank_category: m for m in session.scalars(select(BankCategoryMap))}
    rows = session.execute(
        select(Transaction.bank_category, func.count())
        .where(Transaction.bank_category.is_not(None), Transaction.bank_category != "")
        .group_by(Transaction.bank_category)
        .order_by(func.count().desc(), Transaction.bank_category)
    )
    return [
        BankCategoryOut(
            bank_category=b,
            rows=n,
            mapped=b in maps,
            category_id=maps[b].category_id if b in maps else None,
        )
        for b, n in rows
    ]


@router.put("/bank-categories", response_model=BankCategoryOut)
def map_bank_category(body: BankCategoryIn, session: SessionDep) -> BankCategoryOut:
    if body.category_id is not None and session.get(Category, body.category_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Category {body.category_id} not found")
    m = session.get(BankCategoryMap, body.bank_category)
    if not body.mapped:
        if m is not None:
            session.delete(m)
    elif m is None:
        session.add(BankCategoryMap(bank_category=body.bank_category, category_id=body.category_id))
    else:
        m.category_id = body.category_id
    session.commit()
    n = session.scalar(
        select(func.count())
        .select_from(Transaction)
        .where(Transaction.bank_category == body.bank_category)
    )
    return BankCategoryOut(
        bank_category=body.bank_category,
        rows=n or 0,
        mapped=body.mapped,
        category_id=body.category_id if body.mapped else None,
    )
