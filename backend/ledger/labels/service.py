"""Label persistence: apply rules, bulk label with undo snapshots, notes, rule impact,
Review groups and progress. Matching logic lives in rules.py. Callers commit.

Ownership (plan ruling 2): the payee, category, tags and rule_id of every non-reviewed
row are owned by the rules. apply_rules() recomputes them from scratch, so editing,
disabling or deleting a rule cleanly relabels or un-labels its rows. Rules never touch
`reviewed` rows (unless the owner explicitly overwrites them) and never touch `note`.
"""

import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Final, Literal

from sqlalchemy import ColumnElement, delete, exists, func, or_, select, update
from sqlalchemy.orm import InstrumentedAttribute, Session

from ledger.labels.rules import RuleSpec, RuleTxn, first_match, match_span, ordered, rule_matches
from ledger.models import (
    Account,
    Budget,
    Category,
    CategoryGroup,
    Payee,
    Rule,
    Tag,
    Transaction,
    TransactionSplit,
    TransactionTag,
)
from ledger.money import collapse_ws
from ledger.recurring import service as recurring
from ledger.transfers.matcher import MatchTxn, is_transfer_like
from ledger.transfers.service import linked_ids, transfer_ends, unpaired

SAMPLE_SIZE = 50


class LabelError(Exception):
    pass


class LabelConflict(LabelError):
    """The request can't apply as asked (e.g. a category on a split charge)."""


class _Unset:
    pass


UNSET: Final = _Unset()


@dataclass(frozen=True)
class Snapshot:
    """A row's labels before a bulk edit, for undo."""

    id: int
    payee_id: int | None
    category_id: int | None
    label_state: str
    rule_id: int | None
    tag_ids: tuple[int, ...]


# ---------------------------------------------------------------------------- rules


def rule_spec(rule: Rule) -> RuleSpec:
    return RuleSpec(
        id=rule.id,
        priority=rule.priority,
        match_field=rule.match_field,
        match_op=rule.match_op,
        match_value=rule.match_value,
        enabled=rule.enabled,
        account_id=rule.account_id,
        bank_type=rule.bank_type,
        amount_min_cents=rule.amount_min_cents,
        amount_max_cents=rule.amount_max_cents,
        transfer_from_account_id=rule.transfer_from_account_id,
        transfer_to_account_id=rule.transfer_to_account_id,
        set_payee_id=rule.set_payee_id,
        set_category_id=rule.set_category_id,
        add_tag_ids=tuple(rule.add_tag_ids or ()),
    )


def rule_txn(
    t: Transaction, ends: dict[int, tuple[int | None, int | None]] | None = None
) -> RuleTxn:
    """`ends`: transfer_ends(), for transfer rules (FEAT-0023)."""
    return RuleTxn(
        id=t.id,
        account_id=t.account_id,
        amount_cents=t.amount_cents,
        raw_description=t.raw_description,
        normalized_key=t.normalized_key,
        bank_type=t.bank_type,
        transfer=ends.get(t.id) if ends is not None else None,
    )


@dataclass(frozen=True)
class _Labels:
    payee_id: int | None
    category_id: int | None
    tag_ids: frozenset[int]


class _Context:
    """Lookups shared by apply_rules and rule_impact."""

    def __init__(self, session: Session) -> None:
        self.payee_default = dict(
            session.execute(select(Payee.id, Payee.default_category_id)).all()
        )
        self.tag_ids = set(session.scalars(select(Tag.id)))

    def labels_for(self, spec: RuleSpec) -> _Labels:
        category = spec.set_category_id
        if category is None and spec.set_payee_id is not None:
            category = self.payee_default.get(spec.set_payee_id)
        return _Labels(
            spec.set_payee_id, category, frozenset(t for t in spec.add_tag_ids if t in self.tag_ids)
        )

    def has_action(self, spec: RuleSpec) -> bool:
        """A rule whose payee/category/tags were all deleted labels nothing: skip it so its
        rows don't sit at `auto` with no label."""
        lab = self.labels_for(spec)
        return lab.payee_id is not None or lab.category_id is not None or bool(lab.tag_ids)


def _tags_by_txn(session: Session, ids: Iterable[int] | None = None) -> dict[int, set[int]]:
    stmt = select(TransactionTag.transaction_id, TransactionTag.tag_id)
    if ids is not None:
        stmt = stmt.where(TransactionTag.transaction_id.in_(list(ids)))
    out: dict[int, set[int]] = defaultdict(set)
    for txn_id, tag_id in session.execute(stmt):
        out[txn_id].add(tag_id)
    return out


def _set_tags(session: Session, txn_id: int, current: set[int], wanted: Iterable[int]) -> None:
    wanted = set(wanted)
    if wanted == current:
        return
    gone = current - wanted
    if gone:
        session.execute(
            delete(TransactionTag).where(
                TransactionTag.transaction_id == txn_id, TransactionTag.tag_id.in_(gone)
            )
        )
    session.add_all(TransactionTag(transaction_id=txn_id, tag_id=t) for t in wanted - current)


def apply_rules(session: Session, *, overwrite_ids: Iterable[int] = ()) -> int:
    """Recompute rule labels for every non-reviewed row, plus the reviewed rows in
    `overwrite_ids` that a rule matches. Returns the number of rows that changed."""
    overwrite = set(overwrite_ids)
    session.flush()
    ctx = _Context(session)
    specs = ordered(
        candidate
        for r in session.scalars(select(Rule))
        if r.enabled and ctx.has_action(candidate := rule_spec(r))
    )
    rows = list(
        session.scalars(
            select(Transaction).where(
                or_(Transaction.label_state != "reviewed", Transaction.id.in_(overwrite)),
                # A split charge's parts carry its categories: rules leave it alone.
                ~exists().where(TransactionSplit.transaction_id == Transaction.id),
            )
        )
    )
    tags = _tags_by_txn(session)
    ends = transfer_ends(session)
    changed = 0
    used: set[int] = set()
    for t in rows:
        spec = first_match(specs, rule_txn(t, ends))
        if t.label_state == "reviewed" and spec is None:
            continue  # only overwrite a reviewed row with an actual rule label
        if spec is None:
            want, state, rule_id = _Labels(None, None, frozenset()), "unprocessed", None
        else:
            want, state, rule_id = ctx.labels_for(spec), "auto", spec.id
            used.add(spec.id)
        current = tags.get(t.id, set())
        if (t.payee_id, t.category_id, frozenset(current), t.label_state, t.rule_id) != (
            want.payee_id,
            want.category_id,
            want.tag_ids,
            state,
            rule_id,
        ):
            t.payee_id, t.category_id = want.payee_id, want.category_id
            t.label_state, t.rule_id = state, rule_id
            _set_tags(session, t.id, current, want.tag_ids)
            changed += 1
    now = datetime.now()
    for r in session.scalars(select(Rule).where(Rule.id.in_(used))):
        r.last_applied_at = now
    session.flush()
    if changed:
        recurring.mark_stale(session)  # rule payees regroup charges (BUG-0008)
    return changed


# ---------------------------------------------------------------------- bulk labels


def snapshot(session: Session, ids: Sequence[int]) -> list[Snapshot]:
    rows = session.scalars(select(Transaction).where(Transaction.id.in_(ids))).all()
    tags = _tags_by_txn(session, ids)
    return [
        Snapshot(
            t.id, t.payee_id, t.category_id, t.label_state, t.rule_id, tuple(sorted(tags[t.id]))
        )
        for t in sorted(rows, key=lambda t: t.id)
    ]


def _check_exists(session: Session, model: type, ids: Iterable[int | None], what: str) -> None:
    wanted = {i for i in ids if i is not None}
    if not wanted:
        return
    found = set(session.scalars(select(model.id).where(model.id.in_(wanted))))  # type: ignore[attr-defined]
    missing = wanted - found
    if missing:
        raise LabelError(f"Unknown {what} id(s): {sorted(missing)}")


def label(
    session: Session,
    ids: Sequence[int],
    *,
    payee_id: int | None | _Unset = UNSET,
    category_id: int | None | _Unset = UNSET,
    add_tag_ids: Iterable[int] = (),
    remove_tag_ids: Iterable[int] = (),
    state: Literal["reviewed", "unprocessed"] | None = None,
) -> tuple[list[Snapshot], int]:
    """Label rows by hand. Any label change marks them `reviewed`. `state="reviewed"`
    confirms the current labels; `state="unprocessed"` hands the rows back to the rules
    (they become `auto` if a rule matches). Returns the before-snapshots for undo and how
    many split rows kept their parts' categories (a category is skipped on them, BUG-0018)."""
    ids = sorted(set(ids))
    add, remove = set(add_tag_ids), set(remove_tag_ids)
    _check_exists(session, Transaction, ids, "transaction")
    if not isinstance(payee_id, _Unset):
        _check_exists(session, Payee, [payee_id], "payee")
    if not isinstance(category_id, _Unset):
        _check_exists(session, Category, [category_id], "category")
    _check_exists(session, Tag, add | remove, "tag")

    before = snapshot(session, ids)
    tags = _tags_by_txn(session, ids)
    edits = not isinstance(payee_id, _Unset) or not isinstance(category_id, _Unset) or add or remove
    # A split charge stays reviewed: rules skip it, so "back to rules" would strand it.
    split_rows = set(
        session.scalars(
            select(TransactionSplit.transaction_id).where(TransactionSplit.transaction_id.in_(ids))
        )
    )
    for t in session.scalars(select(Transaction).where(Transaction.id.in_(ids))):
        if not isinstance(payee_id, _Unset):
            t.payee_id = payee_id
        if not isinstance(category_id, _Unset) and t.id not in split_rows:
            t.category_id = category_id  # a split's parts carry its categories (FEAT-0007)
        if add or remove:
            current = tags.get(t.id, set())
            _set_tags(session, t.id, current, (current | add) - remove)
        if state == "unprocessed" and t.id not in split_rows:
            t.label_state, t.rule_id = "unprocessed", None
        elif edits or state == "reviewed":
            t.label_state = "reviewed"
    session.flush()
    if state == "unprocessed":
        apply_rules(session)
    recurring.mark_stale(session)  # payees regroup charges into series (BUG-0008)
    skipped = len(split_rows) if not isinstance(category_id, _Unset) else 0
    return before, skipped


def restore(session: Session, snapshots: Iterable[Snapshot]) -> None:
    """Put rows back exactly as snapshotted (undo of label())."""
    snaps = {s.id: s for s in snapshots}
    _check_exists(session, Transaction, snaps, "transaction")
    tags = _tags_by_txn(session, snaps)
    existing_tags = set(session.scalars(select(Tag.id)))
    existing_rules = set(session.scalars(select(Rule.id)))
    # Anything deleted since the snapshot maps to "none" (BUG-0004: it was an FK error).
    existing_payees = set(session.scalars(select(Payee.id)))
    existing_cats = set(session.scalars(select(Category.id)))
    split = set(
        session.scalars(
            select(TransactionSplit.transaction_id).where(
                TransactionSplit.transaction_id.in_(snaps)
            )
        )
    )
    for t in session.scalars(select(Transaction).where(Transaction.id.in_(snaps))):
        s = snaps[t.id]
        t.payee_id = s.payee_id if s.payee_id in existing_payees else None
        if t.id in split:  # its parts carry the categories, and it stays reviewed (FEAT-0007)
            t.category_id, t.label_state, t.rule_id = None, "reviewed", None
        else:
            t.category_id = s.category_id if s.category_id in existing_cats else None
            t.label_state = s.label_state
            t.rule_id = s.rule_id if s.rule_id in existing_rules else None
        _set_tags(session, t.id, tags.get(t.id, set()), set(s.tag_ids) & existing_tags)
    session.flush()
    # Restored non-reviewed rows follow today's rules (a rule may have been saved since).
    apply_rules(session)
    recurring.mark_stale(session)


def set_note(session: Session, txn_id: int, note: str | None) -> Transaction:
    t = session.get(Transaction, txn_id)
    if t is None:
        raise LabelError(f"Unknown transaction id(s): [{txn_id}]")
    t.note = (note or "").strip() or None
    session.flush()
    return t


# --------------------------------------------------------------------- rule impact

Bucket = Literal["new_label", "already_same", "reviewed_different", "earlier_rule"]


@dataclass
class ImpactRow:
    txn: Transaction
    bucket: Bucket
    span: tuple[int, int] | None


@dataclass
class Impact:
    count: int = 0
    sum_cents: int = 0
    new_label: int = 0
    already_same: int = 0
    reviewed_different: int = 0
    earlier_rule_wins: int = 0
    reviewed_different_ids: list[int] = field(default_factory=list)
    sample: list[ImpactRow] = field(default_factory=list)


def rule_impact(session: Session, spec: RuleSpec) -> Impact:
    """What saving `spec` would do. `spec.id` is the rule being edited (0 for a new one,
    which runs after every existing rule unless its priority says otherwise)."""
    ctx = _Context(session)
    others = [
        o
        for r in session.scalars(select(Rule))
        if r.enabled and r.id != spec.id and ctx.has_action(o := rule_spec(r))
    ]
    rules = ordered([*others, spec])
    want = ctx.labels_for(spec)
    rows = session.scalars(
        select(Transaction)
        .where(Transaction.dismissed_at.is_(None))  # dismissed pending rows (FEAT-0012)
        .order_by(Transaction.posted_date.desc(), Transaction.id.desc())
    ).all()
    tags = _tags_by_txn(session)
    ends = transfer_ends(session)
    out = Impact()
    for t in rows:
        rt = rule_txn(t, ends)
        if not rule_matches(spec, rt):
            continue
        bucket: Bucket
        if t.label_state == "reviewed":
            same = (t.payee_id, t.category_id) == (want.payee_id, want.category_id) and (
                want.tag_ids <= tags.get(t.id, set())
            )
            # Only rows this rule would win can be overwritten (apply_rules uses the winner).
            wins = first_match(rules, rt) is spec
            bucket = "already_same" if same else "reviewed_different" if wins else "earlier_rule"
        else:
            bucket = "new_label" if first_match(rules, rt) is spec else "earlier_rule"
        out.count += 1
        out.sum_cents += t.amount_cents
        if bucket == "new_label":
            out.new_label += 1
        elif bucket == "already_same":
            out.already_same += 1
        elif bucket == "reviewed_different":
            out.reviewed_different += 1
            out.reviewed_different_ids.append(t.id)
        else:
            out.earlier_rule_wins += 1
        if len(out.sample) < SAMPLE_SIZE:
            out.sample.append(ImpactRow(t, bucket, match_span(spec, rt)))
    return out


# --------------------------------------------------------------------------- groups

_VARIANT_DROP = [
    re.compile(r"TRANSACTION#:\s*\d+", re.I),
    re.compile(r"\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b"),
    re.compile(r"\b\d{3}[-.]?\d{3}[-.]?\d{4}\b|\b\d{3}-\d{7}\b"),  # phone numbers
    re.compile(r"\d{5,}"),
    # Order/reference IDs mixing letters and digits (AMAZON MKTPL*7Q1234X)
    re.compile(r"\b(?=[A-Z]*\d)(?=\d*[A-Z])[A-Z0-9]{5,}\b"),
]


def variant_text(raw: str) -> str:
    """A raw description without dates, transaction refs and long digit runs, so the
    same store collapses to one variant while different store numbers stay apart."""
    s = collapse_ws(raw.upper())
    for p in _VARIANT_DROP:
        s = p.sub(" ", s)
    return collapse_ws(s)


@dataclass
class Variant:
    text: str
    count: int = 0
    sum_cents: int = 0
    ids: list[int] = field(default_factory=list)


@dataclass
class Suggestion:
    payee_id: int | None
    category_id: int | None
    count: int
    # Every labelled reviewed row of the key has this label and none is split (FEAT-0022):
    # the merchant is "seen before" and its new rows can be labelled the same way by a rule.
    consistent: bool = False


@dataclass
class Group:
    key: str
    count: int = 0
    sum_cents: int = 0
    first_date: date | None = None
    last_date: date | None = None
    account_ids: list[int] = field(default_factory=list)
    transfer_like: bool = False
    variants: list[Variant] = field(default_factory=list)
    suggestion: Suggestion | None = None
    # (month, cents, count) for every month from first to last row (FEAT-0013 chart).
    monthly: list[tuple[str, int, int]] = field(default_factory=list)

    @property
    def ids(self) -> list[int]:
        return [i for v in self.variants for i in v.ids]


def _month_series(by_month: dict[str, list[int]]) -> list[tuple[str, int, int]]:
    """Every month from the first to the last, empty months as zeros."""
    if not by_month:
        return []
    first, last = min(by_month), max(by_month)
    y, m = int(first[:4]), int(first[5:])
    out = []
    while True:
        key = f"{y:04d}-{m:02d}"
        cents, count = by_month.get(key, [0, 0])
        out.append((key, cents, count))
        if key >= last:
            return out
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def history_labels(
    session: Session, keys: Iterable[str]
) -> dict[str, tuple[Counter[tuple[int | None, int | None]], bool]]:
    """Per key: how its reviewed rows are labelled ((payee, category) → rows, unlabelled rows
    left out), and whether any of them is split."""
    keys = list(keys)
    out: dict[str, tuple[Counter[tuple[int | None, int | None]], bool]] = {}
    split = exists().where(TransactionSplit.transaction_id == Transaction.id)
    for key, payee, cat, is_split in session.execute(
        select(
            Transaction.normalized_key, Transaction.payee_id, Transaction.category_id, split
        ).where(
            Transaction.label_state == "reviewed",
            Transaction.dismissed_at.is_(None),
            Transaction.normalized_key.in_(keys),
        )
    ):
        counts, any_split = out.get(key, (Counter(), False))
        if payee is not None or cat is not None:
            counts[(payee, cat)] += 1
        out[key] = (counts, any_split or bool(is_split))
    return {k: v for k, v in out.items() if v[0] or v[1]}


def known_label(
    counts: Counter[tuple[int | None, int | None]], any_split: bool
) -> tuple[int | None, int | None] | None:
    """The one label every labelled reviewed row of a key has, if it has exactly one and
    none of the rows is split (a split charge has no single label to repeat)."""
    if any_split or len(counts) != 1:
        return None
    return next(iter(counts))


def group_rows(session: Session) -> list[Transaction]:
    """The rows Review › Groups shows: unprocessed, not in a transfer, not on a loan, and not
    waiting in Transfers › Unpaired (FEAT-0022: those are resolved there, not by labelling)."""
    linked = linked_ids(session) | {t.id for t in unpaired(session)}
    kinds = {a.id: a.kind for a in session.scalars(select(Account))}
    return [
        t
        for t in session.scalars(
            select(Transaction)
            .where(Transaction.label_state == "unprocessed", Transaction.dismissed_at.is_(None))
            .order_by(Transaction.posted_date, Transaction.id)
        )
        if t.id not in linked and kinds.get(t.account_id) != "liability"  # FEAT-0018
    ]


def groups(session: Session) -> list[Group]:
    """`group_rows` grouped by normalized key. Sorted by count, then absolute total."""
    kinds = {a.id: a.kind for a in session.scalars(select(Account))}
    rows = group_rows(session)
    by_key: dict[str, Group] = {}
    variants: dict[tuple[str, str], Variant] = {}
    accounts: dict[str, set[int]] = defaultdict(set)
    for t in rows:
        g = by_key.setdefault(t.normalized_key, Group(t.normalized_key))
        g.count += 1
        g.sum_cents += t.amount_cents
        g.first_date = g.first_date or t.posted_date
        g.last_date = t.posted_date
        accounts[g.key].add(t.account_id)
        if t.status == "posted" and not t.not_transfer:
            match = MatchTxn(
                t.id, t.account_id, t.posted_date, t.amount_cents, t.raw_description, t.bank_type
            )
            g.transfer_like = g.transfer_like or is_transfer_like(
                match, kinds.get(t.account_id, "")
            )
        text = variant_text(t.raw_description)
        v = variants.get((g.key, text))
        if v is None:
            v = variants[(g.key, text)] = Variant(text)
            g.variants.append(v)
        v.count += 1
        v.sum_cents += t.amount_cents
        v.ids.append(t.id)

    history = history_labels(session, by_key)
    months: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for t in rows:
        m = months[t.normalized_key][t.posted_date.strftime("%Y-%m")]
        m[0] += t.amount_cents
        m[1] += 1
    for g in by_key.values():
        g.monthly = _month_series(months[g.key])
        g.account_ids = sorted(accounts[g.key])
        g.variants.sort(key=lambda v: (-v.count, v.text))
        counts, any_split = history.get(g.key, (Counter(), False))
        if counts:
            (payee, cat), n = counts.most_common(1)[0]
            g.suggestion = Suggestion(payee, cat, n, known_label(counts, any_split) is not None)
    return sorted(by_key.values(), key=lambda g: (-g.count, -abs(g.sum_cents), g.key))


# ------------------------------------------------------------------------- progress


@dataclass
class Progress:
    total: int = 0
    reviewed: int = 0
    auto: int = 0
    unprocessed: int = 0
    transfers: int = 0

    @property
    def processed(self) -> int:
        return self.total - self.unprocessed


@dataclass
class AccountProgress(Progress):
    account_id: int = 0


@dataclass
class ProgressReport(Progress):
    accounts: list[AccountProgress] = field(default_factory=list)


def progress(session: Session) -> ProgressReport:
    """Rows in a transfer count as processed (plan ruling 1); every other row counts by
    its label_state. Rows on a liability account are not in the labeling queue."""
    linked = linked_ids(session)
    report = ProgressReport()
    per: dict[int, AccountProgress] = {}
    for txn_id, account_id, state in session.execute(
        select(Transaction.id, Transaction.account_id, Transaction.label_state).where(
            Transaction.dismissed_at.is_(None),
            Transaction.account_id.not_in(select(Account.id).where(Account.kind == "liability")),
        )
    ):
        acc = per.setdefault(account_id, AccountProgress(account_id=account_id))
        for p in (report, acc):
            p.total += 1
            if txn_id in linked:
                p.transfers += 1
            elif state == "reviewed":
                p.reviewed += 1
            elif state == "auto":
                p.auto += 1
            else:
                p.unprocessed += 1
    report.accounts = [per[k] for k in sorted(per)]
    return report


def _count_by(session: Session, col: InstrumentedAttribute[int | None]) -> dict[int, int]:
    rows = session.execute(select(col, func.count()).where(col.is_not(None)).group_by(col))
    return {k: n for k, n in rows if k is not None}


def _category_usage(session: Session) -> dict[int, int]:
    """Rows per category, a split charge counting once for each category its parts use
    (BUG-0018)."""
    pairs = (
        select(Transaction.id.label("txn"), Transaction.category_id.label("cat"))
        .where(Transaction.category_id.is_not(None))
        .union(
            select(TransactionSplit.transaction_id, TransactionSplit.category_id).where(
                TransactionSplit.category_id.is_not(None)
            )
        )
        .subquery()
    )
    rows = session.execute(select(pairs.c.cat, func.count()).group_by(pairs.c.cat))
    return {k: n for k, n in rows if k is not None}


def usage_counts(session: Session) -> dict[str, dict[int, int]]:
    """How many rows use each payee, category and tag (combobox ranking, settings)."""
    return {
        "payee": _count_by(session, Transaction.payee_id),
        "category": _category_usage(session),
        "tag": _count_by(session, TransactionTag.tag_id),
    }


# ------------------------------------------------------------ category group delete


@dataclass(frozen=True)
class GroupImpact:
    categories: int
    transactions: int
    rules: int
    budgets: int


def _group_category_ids(session: Session, group_id: int) -> list[int]:
    return list(session.scalars(select(Category.id).where(Category.group_id == group_id)))


def category_group_impact(session: Session, group_id: int) -> GroupImpact:
    cats = _group_category_ids(session, group_id)

    def count(
        model: type[Transaction] | type[Rule] | type[Budget], cond: ColumnElement[bool]
    ) -> int:
        return session.scalar(select(func.count()).select_from(model).where(cond)) or 0

    return GroupImpact(
        categories=len(cats),
        transactions=count(
            Transaction,
            or_(
                Transaction.category_id.in_(cats),
                Transaction.id.in_(
                    select(TransactionSplit.transaction_id).where(
                        TransactionSplit.category_id.in_(cats)
                    )
                ),
            ),
        ),
        rules=count(Rule, Rule.set_category_id.in_(cats)),
        budgets=count(Budget, Budget.category_id.in_(cats)),
    )


def delete_category_group(session: Session, group_id: int) -> GroupImpact:
    """FEAT-0017: rows lose the category. Reviewed rows stay reviewed, keeping the payee,
    tags and notes set by hand (re-running rules would wipe them); rows the rules labelled
    go back to the rules. A rule left with nothing to set is disabled, not deleted; budgets
    on the categories go. Flushes; the caller commits."""
    if session.get(CategoryGroup, group_id) is None:
        raise LabelError("Category group not found")
    impact = category_group_impact(session, group_id)
    cats = _group_category_ids(session, group_id)
    session.execute(
        update(Transaction).where(Transaction.category_id.in_(cats)).values(category_id=None)
    )
    for rule in session.scalars(select(Rule).where(Rule.set_category_id.in_(cats))):
        rule.set_category_id = None
        if rule.set_payee_id is None and not rule.add_tag_ids:
            rule.enabled = False
    session.execute(
        update(Payee).where(Payee.default_category_id.in_(cats)).values(default_category_id=None)
    )
    session.execute(delete(Budget).where(Budget.category_id.in_(cats)))
    session.execute(delete(Category).where(Category.id.in_(cats)))
    session.execute(delete(CategoryGroup).where(CategoryGroup.id == group_id))
    session.flush()
    session.expire_all()
    apply_rules(session)
    recurring.mark_stale(session)  # rules may now set payees that regroup series
    return impact
