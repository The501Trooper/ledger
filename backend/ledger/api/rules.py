"""Rules: CRUD, ordering, impact preview and apply (spec §6). Every change re-applies
the rules, so non-reviewed rows always reflect the current rule set."""

from datetime import date

from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ledger.api.deps import SessionDep
from ledger.api.schemas import (
    ApplyOut,
    ImpactOut,
    ImpactRowOut,
    RuleBase,
    RuleIn,
    RuleOrderIn,
    RuleOrderOut,
    RuleOut,
    RulePreviewIn,
    RuleUpdate,
)
from ledger.api.transfers import txn_out
from ledger.labels import service
from ledger.labels.rules import RuleSpec, field_text, validate_rule
from ledger.models import Account, Category, Payee, Rule, Tag, Transaction

router = APIRouter(prefix="/rules", tags=["rules"])

RULE_FIELDS = (
    "match_field",
    "match_op",
    "match_value",
    "account_id",
    "bank_type",
    "amount_min_cents",
    "amount_max_cents",
    "transfer_from_account_id",
    "transfer_to_account_id",
    "set_payee_id",
    "set_category_id",
    "add_tag_ids",
)


def _rules_out(session: Session, rules: list[Rule]) -> list[RuleOut]:
    stats: dict[int, tuple[int, date | None]] = {
        rid: (n, last)
        for rid, n, last in session.execute(
            select(Transaction.rule_id, func.count(), func.max(Transaction.posted_date))
            .where(
                Transaction.rule_id.is_not(None),
                Transaction.label_state == "auto",
                Transaction.dismissed_at.is_(None),  # BUG-0010
            )
            .group_by(Transaction.rule_id)
        )
        if rid is not None
    }
    return [
        RuleOut.model_validate(r).model_copy(
            update={
                "match_count": stats.get(r.id, (0, None))[0],
                "last_matched": stats.get(r.id, (0, None))[1],
            }
        )
        for r in rules
    ]


def _ordered(session: Session) -> list[Rule]:
    return list(session.scalars(select(Rule).order_by(Rule.priority, Rule.id)))


def _spec(body: RuleBase, rule_id: int, priority: int) -> RuleSpec:
    return RuleSpec(
        id=rule_id,
        priority=priority,
        match_field=body.match_field,
        match_op=body.match_op,
        match_value=body.match_value,
        account_id=body.account_id,
        bank_type=body.bank_type or None,
        amount_min_cents=body.amount_min_cents,
        amount_max_cents=body.amount_max_cents,
        transfer_from_account_id=body.transfer_from_account_id,
        transfer_to_account_id=body.transfer_to_account_id,
        set_payee_id=body.set_payee_id,
        set_category_id=body.set_category_id,
        add_tag_ids=tuple(body.add_tag_ids),
    )


def _validate(session: Session, spec: RuleSpec, *, need_action: bool = True) -> None:
    error = validate_rule(spec)
    if error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, error)
    if need_action and not (spec.set_payee_id or spec.set_category_id or spec.add_tag_ids):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "A rule must set a payee, category or tag"
        )
    for model, ids, what in (
        (Payee, [spec.set_payee_id], "Payee"),
        (Category, [spec.set_category_id], "Category"),
        (
            Account,
            [spec.account_id, spec.transfer_from_account_id, spec.transfer_to_account_id],
            "Account",
        ),
        (Tag, list(spec.add_tag_ids), "Tag"),
    ):
        for i in ids:
            if i is not None and session.get(model, i) is None:
                raise HTTPException(status.HTTP_404_NOT_FOUND, f"{what} {i} not found")


def _next_priority(session: Session) -> int:
    return (session.scalar(select(func.max(Rule.priority))) or 0) + 1


def _reapply(session: Session, rule: Rule, overwrite_reviewed: bool) -> None:
    session.flush()
    overwrite: list[int] = []
    if overwrite_reviewed:
        overwrite = service.rule_impact(session, service.rule_spec(rule)).reviewed_different_ids
    service.apply_rules(session, overwrite_ids=overwrite)


@router.get("", response_model=list[RuleOut])
def list_rules(session: SessionDep) -> list[RuleOut]:
    return _rules_out(session, _ordered(session))


@router.post("", response_model=RuleOut, status_code=status.HTTP_201_CREATED)
def create_rule(body: RuleIn, session: SessionDep) -> RuleOut:
    priority = body.priority if body.priority is not None else _next_priority(session)
    _validate(session, _spec(body, 0, priority))
    if body.priority is not None:  # make room: later rules move down one
        for r in session.scalars(select(Rule).where(Rule.priority >= priority)):
            r.priority += 1
    rule = Rule(
        name=body.name.strip(),
        priority=priority,
        enabled=body.enabled,
        **{k: getattr(body, k) for k in RULE_FIELDS},
    )
    rule.bank_type = rule.bank_type or None
    session.add(rule)
    _reapply(session, rule, body.overwrite_reviewed)
    session.commit()
    [out] = _rules_out(session, [rule])
    return out


@router.patch("/{rule_id}", response_model=RuleOut)
def update_rule(rule_id: int, body: RuleUpdate, session: SessionDep) -> RuleOut:
    rule = session.get(Rule, rule_id)
    if rule is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Rule not found")
    fields = body.model_dump(exclude_unset=True, exclude={"overwrite_reviewed"})
    for key in ("name", "enabled", "match_field", "match_op", "match_value", "add_tag_ids"):
        if key in fields and fields[key] is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{key} cannot be null")
    merged = RuleBase.model_validate(
        {k: getattr(rule, k) for k in RULE_FIELDS}
        | {k: v for k, v in fields.items() if k in RULE_FIELDS}
    )
    # Renaming or toggling must always work, even for a rule whose payee/tags were deleted.
    _validate(
        session,
        _spec(merged, rule.id, rule.priority),
        need_action=bool(set(fields) - {"name", "enabled"}),
    )
    for key, value in fields.items():
        setattr(rule, key, value.strip() if key == "name" else value)
    rule.bank_type = rule.bank_type or None
    _reapply(session, rule, body.overwrite_reviewed)
    session.commit()
    [out] = _rules_out(session, [rule])
    return out


@router.delete("/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_rule(rule_id: int, session: SessionDep) -> Response:
    rule = session.get(Rule, rule_id)
    if rule is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Rule not found")
    session.delete(rule)
    session.flush()
    service.apply_rules(session)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/order", response_model=RuleOrderOut)
def reorder(body: RuleOrderIn, session: SessionDep) -> RuleOrderOut:
    """Set priorities from the given order. It must list every rule exactly once."""
    rules = {r.id: r for r in _ordered(session)}
    if sorted(body.ids) != sorted(rules):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "ids must list every rule exactly once"
        )
    for i, rid in enumerate(body.ids, 1):
        rules[rid].priority = i
    changed = service.apply_rules(session)
    session.commit()
    return RuleOrderOut(rules=_rules_out(session, _ordered(session)), changed=changed)


@router.post("/preview", response_model=ImpactOut)
def preview(body: RulePreviewIn, session: SessionDep) -> ImpactOut:
    """What saving this rule would do, without saving it. `rule_id` previews an edit of
    an existing rule (it replaces that rule); otherwise the rule runs after all others
    unless `priority` says otherwise."""
    existing = session.get(Rule, body.rule_id) if body.rule_id is not None else None
    if body.rule_id is not None and existing is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Rule not found")
    priority = body.priority
    if priority is None:
        priority = existing.priority if existing else _next_priority(session)
    spec = _spec(body, existing.id if existing else 0, priority)
    _validate(session, spec, need_action=False)
    impact = service.rule_impact(session, spec)
    outs = {o.id: o for o in txn_out(session, [row.txn for row in impact.sample])}
    return ImpactOut(
        count=impact.count,
        sum_cents=impact.sum_cents,
        new_label=impact.new_label,
        already_same=impact.already_same,
        reviewed_different=impact.reviewed_different,
        earlier_rule_wins=impact.earlier_rule_wins,
        sample=[
            ImpactRowOut(
                txn=outs[row.txn.id],
                bucket=row.bucket,
                field_text=field_text(spec, service.rule_txn(row.txn)),
                span=list(row.span) if row.span else None,
            )
            for row in impact.sample
        ],
    )


@router.post("/apply", response_model=ApplyOut)
def apply_all(session: SessionDep) -> ApplyOut:
    changed = service.apply_rules(session)
    session.commit()
    return ApplyOut(changed=changed)
