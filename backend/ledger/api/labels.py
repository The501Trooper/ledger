"""Payees, categories, tags, bulk labels with undo, and the Review groups/progress."""

from dataclasses import asdict

from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ledger.api.deps import SessionDep
from ledger.api.schemas import (
    AccountProgressOut,
    CategoryGroupImpactOut,
    CategoryGroupIn,
    CategoryGroupOut,
    CategoryGroupUpdate,
    CategoryIn,
    CategoryOut,
    CategoryUpdate,
    GroupMonthOut,
    GroupOut,
    GroupSuggestionOut,
    LabelIn,
    LabelOut,
    PayeeIn,
    PayeeOut,
    PayeeUpdate,
    ProgressOut,
    RestoreIn,
    RuleSuggestionOut,
    SnapshotModel,
    TagIn,
    TagOut,
    VariantOut,
)
from ledger.api.suggestions import suggestion_out
from ledger.labels import service, suggest
from ledger.models import Category, CategoryGroup, Payee, Rule, Tag

router = APIRouter(tags=["labels"])


def _not_found(what: str) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, f"{what} not found")


def _conflict(name: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, f"{name!r} already exists")


def _name_taken(session: Session, col: object, name: str, *where: object) -> bool:
    stmt = select(func.count()).where(func.lower(col) == name.strip().lower(), *where)  # type: ignore[arg-type]
    return bool(session.scalar(stmt))


# ------------------------------------------------------------------------- payees


@router.get("/payees", response_model=list[PayeeOut])
def list_payees(session: SessionDep) -> list[PayeeOut]:
    usage = service.usage_counts(session)["payee"]
    return [
        PayeeOut.model_validate(p).model_copy(update={"usage": usage.get(p.id, 0)})
        for p in session.scalars(select(Payee).order_by(func.lower(Payee.name)))
    ]


def _check_category(session: Session, category_id: int | None) -> None:
    if category_id is not None and session.get(Category, category_id) is None:
        raise _not_found("Category")


@router.post("/payees", response_model=PayeeOut, status_code=status.HTTP_201_CREATED)
def create_payee(body: PayeeIn, session: SessionDep) -> Payee:
    if _name_taken(session, Payee.name, body.name):
        raise _conflict(body.name)
    _check_category(session, body.default_category_id)
    payee = Payee(name=body.name.strip(), default_category_id=body.default_category_id)
    session.add(payee)
    session.commit()
    return payee


@router.patch("/payees/{payee_id}", response_model=PayeeOut)
def update_payee(payee_id: int, body: PayeeUpdate, session: SessionDep) -> Payee:
    payee = session.get(Payee, payee_id)
    if payee is None:
        raise _not_found("Payee")
    fields = body.model_dump(exclude_unset=True)
    if "name" in fields:
        if body.name is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "name cannot be null")
        if _name_taken(session, Payee.name, body.name, Payee.id != payee_id):
            raise _conflict(body.name)
        payee.name = body.name.strip()
    if "default_category_id" in fields:
        _check_category(session, body.default_category_id)
        payee.default_category_id = body.default_category_id
        service.apply_rules(session)  # rules that set only this payee pick up the default
    session.commit()
    return payee


@router.delete("/payees/{payee_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_payee(payee_id: int, session: SessionDep) -> Response:
    payee = session.get(Payee, payee_id)
    if payee is None:
        raise _not_found("Payee")
    session.delete(payee)
    session.flush()
    service.apply_rules(session)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------------------------- categories


@router.get("/categories", response_model=list[CategoryGroupOut])
def list_categories(session: SessionDep) -> list[CategoryGroupOut]:
    """Category groups with their categories (archived included; pickers hide them)."""
    usage = service.usage_counts(session)["category"]
    cats: dict[int, list[CategoryOut]] = {}
    for c in session.scalars(select(Category).order_by(Category.sort, Category.name)):
        cats.setdefault(c.group_id, []).append(
            CategoryOut.model_validate(c).model_copy(update={"usage": usage.get(c.id, 0)})
        )
    return [
        CategoryGroupOut.model_validate(g).model_copy(update={"categories": cats.get(g.id, [])})
        for g in session.scalars(
            select(CategoryGroup).order_by(CategoryGroup.sort, CategoryGroup.id)
        )
    ]


@router.post(
    "/category-groups", response_model=CategoryGroupOut, status_code=status.HTTP_201_CREATED
)
def create_group(body: CategoryGroupIn, session: SessionDep) -> CategoryGroup:
    if _name_taken(session, CategoryGroup.name, body.name):
        raise _conflict(body.name)
    sort = (session.scalar(select(func.max(CategoryGroup.sort))) or 0) + 1
    group = CategoryGroup(name=body.name.strip(), kind=body.kind, sort=sort)
    session.add(group)
    session.commit()
    return group


@router.patch("/category-groups/{group_id}", response_model=CategoryGroupOut)
def update_group(group_id: int, body: CategoryGroupUpdate, session: SessionDep) -> CategoryGroupOut:
    group = session.get(CategoryGroup, group_id)
    if group is None:
        raise _not_found("Category group")
    fields = body.model_dump(exclude_unset=True, exclude_none=True)
    if "name" in fields and _name_taken(
        session, CategoryGroup.name, fields["name"], CategoryGroup.id != group_id
    ):
        raise _conflict(fields["name"])
    for key, value in fields.items():
        setattr(group, key, value.strip() if isinstance(value, str) else value)
    session.commit()
    return CategoryGroupOut.model_validate(group)


@router.get("/category-groups/{group_id}/impact", response_model=CategoryGroupImpactOut)
def group_impact(group_id: int, session: SessionDep) -> CategoryGroupImpactOut:
    """What deleting the group would change (FEAT-0017), for the confirm dialog."""
    if session.get(CategoryGroup, group_id) is None:
        raise _not_found("Category group")
    return CategoryGroupImpactOut.model_validate(
        asdict(service.category_group_impact(session, group_id))
    )


@router.delete("/category-groups/{group_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_group(group_id: int, session: SessionDep) -> Response:
    try:
        service.delete_category_group(session, group_id)
    except service.LabelError as e:
        raise _not_found("Category group") from e
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/categories", response_model=CategoryOut, status_code=status.HTTP_201_CREATED)
def create_category(body: CategoryIn, session: SessionDep) -> Category:
    if session.get(CategoryGroup, body.group_id) is None:
        raise _not_found("Category group")
    if _name_taken(session, Category.name, body.name, Category.group_id == body.group_id):
        raise _conflict(body.name)
    sort = (
        session.scalar(select(func.max(Category.sort)).where(Category.group_id == body.group_id))
        or 0
    ) + 1
    cat = Category(group_id=body.group_id, name=body.name.strip(), sort=sort)
    session.add(cat)
    session.commit()
    return cat


@router.patch("/categories/{category_id}", response_model=CategoryOut)
def update_category(category_id: int, body: CategoryUpdate, session: SessionDep) -> Category:
    """Rename, move, re-sort or archive. Categories are archived, never deleted, so rows
    keep their label."""
    cat = session.get(Category, category_id)
    if cat is None:
        raise _not_found("Category")
    fields = body.model_dump(exclude_unset=True, exclude_none=True)
    group_id = fields.get("group_id", cat.group_id)
    if session.get(CategoryGroup, group_id) is None:
        raise _not_found("Category group")
    name = fields.get("name", cat.name)
    if _name_taken(
        session, Category.name, name, Category.group_id == group_id, Category.id != category_id
    ):
        raise _conflict(name)
    for key, value in fields.items():
        setattr(cat, key, value.strip() if isinstance(value, str) else value)
    session.commit()
    return cat


# --------------------------------------------------------------------------- tags


@router.get("/tags", response_model=list[TagOut])
def list_tags(session: SessionDep) -> list[TagOut]:
    usage = service.usage_counts(session)["tag"]
    return [
        TagOut.model_validate(t).model_copy(update={"usage": usage.get(t.id, 0)})
        for t in session.scalars(select(Tag).order_by(func.lower(Tag.name)))
    ]


@router.post("/tags", response_model=TagOut, status_code=status.HTTP_201_CREATED)
def create_tag(body: TagIn, session: SessionDep) -> Tag:
    if _name_taken(session, Tag.name, body.name):
        raise _conflict(body.name)
    tag = Tag(name=body.name.strip())
    session.add(tag)
    session.commit()
    return tag


@router.patch("/tags/{tag_id}", response_model=TagOut)
def rename_tag(tag_id: int, body: TagIn, session: SessionDep) -> Tag:
    tag = session.get(Tag, tag_id)
    if tag is None:
        raise _not_found("Tag")
    if _name_taken(session, Tag.name, body.name, Tag.id != tag_id):
        raise _conflict(body.name)
    tag.name = body.name.strip()
    session.commit()
    return tag


@router.delete("/tags/{tag_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_tag(tag_id: int, session: SessionDep) -> Response:
    tag = session.get(Tag, tag_id)
    if tag is None:
        raise _not_found("Tag")
    session.delete(tag)
    for rule in session.scalars(select(Rule)):  # rules must not keep a dangling tag id
        if tag_id in (rule.add_tag_ids or []):
            rule.add_tag_ids = [t for t in rule.add_tag_ids if t != tag_id]
    session.flush()
    service.apply_rules(session)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------- bulk labels


@router.post("/labels", response_model=LabelOut)
def label(body: LabelIn, session: SessionDep) -> LabelOut:
    given = body.model_fields_set
    try:
        before, skipped = service.label(
            session,
            body.ids,
            payee_id=body.payee_id if "payee_id" in given else service.UNSET,
            category_id=body.category_id if "category_id" in given else service.UNSET,
            add_tag_ids=body.add_tag_ids,
            remove_tag_ids=body.remove_tag_ids,
            state=body.state,
        )
    except service.LabelConflict as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e
    except service.LabelError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    session.commit()
    return LabelOut(
        before=[
            SnapshotModel(
                id=s.id,
                payee_id=s.payee_id,
                category_id=s.category_id,
                label_state=s.label_state,
                rule_id=s.rule_id,
                tag_ids=list(s.tag_ids),
            )
            for s in before
        ],
        skipped_split=skipped,
    )


@router.post("/labels/restore", status_code=status.HTTP_204_NO_CONTENT)
def restore(body: RestoreIn, session: SessionDep) -> Response:
    """Undo a bulk label: put rows back exactly as the `before` snapshot says."""
    try:
        service.restore(
            session,
            [
                service.Snapshot(
                    s.id, s.payee_id, s.category_id, s.label_state, s.rule_id, tuple(s.tag_ids)
                )
                for s in body.before
            ],
        )
    except service.LabelError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------------ review


@router.get("/review/groups", response_model=list[GroupOut])
def review_groups(session: SessionDep) -> list[GroupOut]:
    gs = service.groups(session)
    # FEAT-0010: the best-ranked suggested rule that covers each group's key
    rule_for: dict[str, RuleSuggestionOut] = {}
    for s in suggest.load(session, gs):
        for k in s.keys:
            rule_for.setdefault(k, suggestion_out(s))
    return [
        GroupOut(
            key=g.key,
            count=g.count,
            sum_cents=g.sum_cents,
            first_date=g.first_date,
            last_date=g.last_date,
            account_ids=g.account_ids,
            transfer_like=g.transfer_like,
            monthly=[GroupMonthOut(month=m, cents=c, count=n) for m, c, n in g.monthly],
            variants=[
                VariantOut(text=v.text, count=v.count, sum_cents=v.sum_cents, ids=v.ids)
                for v in g.variants
            ],
            suggestion=GroupSuggestionOut(
                payee_id=g.suggestion.payee_id,
                category_id=g.suggestion.category_id,
                count=g.suggestion.count,
                consistent=g.suggestion.consistent,
            )
            if g.suggestion
            else None,
            rule_suggestion=rule_for.get(g.key),
        )
        for g in gs
    ]


@router.get("/review/progress", response_model=ProgressOut)
def review_progress(session: SessionDep) -> ProgressOut:
    p = service.progress(session)

    def counts(x: service.Progress) -> dict[str, int]:
        return {
            "total": x.total,
            "reviewed": x.reviewed,
            "auto": x.auto,
            "unprocessed": x.unprocessed,
            "transfers": x.transfers,
            "processed": x.processed,
        }

    return ProgressOut(
        **counts(p),
        accounts=[AccountProgressOut(account_id=a.account_id, **counts(a)) for a in p.accounts],
        in_groups=len(service.group_rows(session)),
    )
