"""Rule suggestions (FEAT-0010, spec 2026-10-11-rule-suggestions-design.md).

Proposes `equals` / `starts_with` rules on the merchant key that would label many
unprocessed rows at once. Nothing is stored except dismissals and the bank category map;
suggestions are recomputed on every read and are deterministic.

Keys are grouped first, so one rule covers a merchant's variants; each group claims its
keys, so a later step only sees what is left:
1. keys under a known merchant's prefix (the starter list, `merchants.py`);
2. prefix families: keys sharing a 2-word prefix (or a 1-word prefix of >= 5 letters),
   when there are >= 3 keys or >= 5 rows;
3. exact keys you labelled alike at least twice;
4. a lone key Chase files under one mapped category.
A group's labels come from, strongest first: your reviewed rows under it (all alike, at
least 2; a group whose rows disagree is not proposed), an existing payee of that name and
the category you use with it, Chase's own category once mapped to one of yours, and the
starter list. Without a payee, one named after the merchant is created on accept.
"""

from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

if TYPE_CHECKING:
    from ledger.labels.service import Group

from ledger.labels.merchants import MERCHANTS
from ledger.models import (
    Account,
    BankCategoryMap,
    Category,
    CategoryGroup,
    Payee,
    RuleSuggestionDismissal,
    Transaction,
    TransactionSplit,
)

HISTORY_MIN = 2  # reviewed rows, all labelled alike
FAMILY_MIN_KEYS = 3
FAMILY_MIN_ROWS = 5
ONE_WORD_MIN = 5  # letters in a 1-word prefix
BANK_MIN_ROWS = 2  # a lone key from bank categories alone needs this many rows
PAYEE_MIN_CHARS = 4  # a payee named by a key's leading words
FIELD = "normalized_key"


@dataclass(frozen=True)
class PoolRow:
    """An unprocessed row a rule could label (not a transfer, not on a loan)."""

    id: int
    key: str
    amount_cents: int
    bank_category: str | None = None


@dataclass(frozen=True)
class Labeled:
    """A reviewed row (not split, not a transfer): the owner's own labels."""

    key: str
    payee_id: int | None
    category_id: int | None


@dataclass(frozen=True)
class Starter:
    prefix: str
    payee_name: str
    category_id: int | None


@dataclass
class Suggestion:
    match_op: str  # equals | starts_with
    match_value: str
    payee_id: int | None  # an existing payee
    payee_name: str | None  # a new payee, created on accept (when payee_id is None)
    category_id: int | None
    source: str  # history | prefix | bank | starter
    reason: str
    match_field: str = FIELD
    count: int = 0
    sum_cents: int = 0
    keys: list[str] = field(default_factory=list)
    row_ids: list[int] = field(default_factory=list)
    # Reviewed rows it matches whose payee or category contradicts it (they keep theirs).
    reviewed_different: int = 0

    @property
    def ident(self) -> tuple[str, str, str]:
        return (self.match_field, self.match_op, self.match_value.upper())


@dataclass(frozen=True)
class Names:
    payees: dict[int, str]
    categories: dict[int, str]  # "Group › Category"
    payee_default: dict[int, int | None]


def norm(s: str) -> str:
    """Upper case, letters and digits only, single spaces: compares payee names and keys."""
    return " ".join("".join(ch if ch.isalnum() else " " for ch in s.upper()).split())


def title(prefix: str) -> str:
    """A payee name from a key prefix: FRESH MART* -> Fresh Mart; a payment
    processor's tag goes (SQ *BLUE BOTTLE -> Blue Bottle)."""
    words = prefix.strip(" *#-.:/").split()
    if len(words) > 1 and words[0].strip("*") in PROCESSORS:
        words = words[1:]
    return " ".join(w.strip("*").capitalize() for w in words) or prefix


def _starts(key: str, prefix: str) -> bool:
    """`key` starts with `prefix` at a word boundary."""
    return key == prefix or (key.startswith(prefix) and not key[len(prefix)].isalnum())


def _matches(op: str, value: str, key: str) -> bool:
    k, v = key.upper(), value.upper()
    return k == v if op == "equals" else k.startswith(v)


def _common_prefix(keys: Iterable[str]) -> str:
    """Longest common prefix of whole words."""
    split = [k.split() for k in keys]
    out: list[str] = []
    for words in zip(*split, strict=False):
        if len(set(words)) != 1:
            break
        out.append(words[0])
    return " ".join(out)


def _consistent(c: Counter[tuple[int | None, int | None]]) -> tuple[int | None, int | None] | None:
    """The label of >= HISTORY_MIN rows when they never contradict each other: at most one
    payee and one category among them (a row may leave either empty)."""
    payees = {p for p, _ in c if p is not None}
    cats = {cat for _, cat in c if cat is not None}
    if sum(c.values()) < HISTORY_MIN or len(payees) > 1 or len(cats) > 1:
        return None
    if not payees and not cats:
        return None
    return (next(iter(payees), None), next(iter(cats), None))


PROCESSORS = frozenset({"SQ", "SQU", "TST", "SP", "PAYPAL", "PP", "PY", "IC", "CLR", "BT", "FS"})


def _conflicts(sg: "Suggestion", payee_id: int | None, category_id: int | None) -> bool:
    return (sg.payee_id is not None and payee_id is not None and payee_id != sg.payee_id) or (
        sg.category_id is not None and category_id is not None and category_id != sg.category_id
    )


def _label_text(names: Names, payee_id: int | None, category_id: int | None) -> str:
    parts = []
    if payee_id is not None:
        parts.append(names.payees.get(payee_id, "?"))
    if category_id is not None:
        parts.append(names.categories.get(category_id, "?"))
    return " · ".join(parts) or "unlabelled"


def suggest(
    pool: Sequence[PoolRow],
    labeled: Sequence[Labeled],
    names: Names,
    bank_map: dict[str, int | None],
    starters: Sequence[Starter],
    dismissed: set[tuple[str, str, str]],
) -> list[Suggestion]:
    by_key: dict[str, list[PoolRow]] = defaultdict(list)
    for r in pool:
        by_key[r.key].append(r)
    hist: dict[str, Counter[tuple[int | None, int | None]]] = defaultdict(Counter)
    by_payee: dict[int, Counter[int | None]] = defaultdict(Counter)
    for lab in labeled:
        hist[lab.key][(lab.payee_id, lab.category_id)] += 1
        if lab.payee_id is not None:
            by_payee[lab.payee_id][lab.category_id] += 1
    payee_by_norm = {norm(n): pid for pid, n in sorted(names.payees.items())}

    def payee_named(value: str) -> int | None:
        """An existing payee named by the key or its leading words (AMAZON MKTPL -> Amazon),
        the longest first; a payment processor's tag is skipped."""
        words = norm(value).split()
        if len(words) > 1 and words[0] in PROCESSORS:
            words = words[1:]
        for n in range(len(words), 0, -1):
            name = " ".join(words[:n])
            if len(name) >= PAYEE_MIN_CHARS and name in payee_by_norm:
                return payee_by_norm[name]
        return None

    def payee_category(pid: int) -> int | None:
        c = by_payee.get(pid)
        if c and len(c) == 1:
            ((cat, n),) = c.items()
            if cat is not None and n >= HISTORY_MIN:
                return cat
        return names.payee_default.get(pid)

    def bank_category(rows: Iterable[PoolRow]) -> int | None:
        """The mapped category when every row with a mapped bank category agrees on it
        (unmapped and ignored bank categories say nothing)."""
        cats = {bank_map[r.bank_category] for r in rows if r.bank_category in bank_map}
        if len(cats) == 1:
            (cat,) = cats
            return cat
        return None

    def starter_for(key: str) -> Starter | None:
        best = None
        for s in starters:
            if _starts(key, s.prefix) and (best is None or len(s.prefix) > len(best.prefix)):
                best = s
        return best

    out: list[Suggestion] = []
    claimed: set[str] = set()

    def history_under(op: str, value: str) -> Counter[tuple[int | None, int | None]]:
        under: Counter[tuple[int | None, int | None]] = Counter()
        for k, c in hist.items():
            if _matches(op, value, k):
                under.update(c)
        return under

    def group(op: str, value: str, keys: list[str], starter: Starter | None, kind: str) -> None:
        """Propose one rule for `keys`, unless reviewed rows under it disagree (then the
        keys are left to exact history)."""
        rows = [r for k in keys for r in by_key[k]]
        under = history_under(op, value)
        label = _consistent(under)
        if under and label is None:
            return
        why: list[str] = []
        named = payee_named(value)
        if named is None and starter is not None:
            named = payee_by_norm.get(norm(starter.payee_name))
        payee_name: str | None = None
        source = kind
        if label is not None:
            # Your labels win; only a missing payee is filled in by name.
            payee_id, category_id = label
            source = "history"
            why.append(f"you labelled {sum(under.values())} like it {_label_text(names, *label)}")
            if payee_id is None and named is not None:
                payee_id = named
        else:
            payee_id, category_id = named, None
            if payee_id is not None:
                category_id = payee_category(payee_id)
                why.append(f"you have a payee {names.payees[payee_id]}")
            if category_id is None:
                category_id = bank_category(rows)
                if category_id is not None:
                    source = "bank"
                    why.append("Chase files them under one category")
            if category_id is None and starter is not None and starter.category_id is not None:
                category_id = starter.category_id
                source = "starter"
                why.append("a common merchant")
            if payee_id is None:
                payee_name = starter.payee_name if starter else title(value)
        what = f"{len(rows)} row{'s' if len(rows) != 1 else ''}"
        if len(keys) > 1:
            what += f" across {len(keys)} merchant keys"
        out.append(
            Suggestion(
                op, value, payee_id, payee_name, category_id, source, "; ".join([what, *why])
            )
        )
        claimed.update(keys)

    # 1. Known merchants: keys under one starter prefix form a group.
    by_starter: dict[str, list[str]] = defaultdict(list)
    starter_of: dict[str, Starter] = {}
    for key in sorted(by_key):
        st = starter_for(key)
        if st is not None:
            by_starter[st.prefix].append(key)
            starter_of[st.prefix] = st
    for prefix in sorted(
        by_starter, key=lambda p: (-sum(len(by_key[k]) for k in by_starter[p]), p)
    ):
        group("starts_with", prefix, by_starter[prefix], starter_of[prefix], "starter")

    # 2. Prefix families on what is left: 2-word prefixes, then 1-word ones. A payment
    # processor's tag (SQ, TST, PAYPAL …) is not a word of the merchant's name.
    def head(key: str, words: int) -> str | None:
        w = key.split()
        lead = 1 if len(w) > 1 and w[0].strip("*") in PROCESSORS else 0
        name = w[lead:]
        if words == 2 and len(name) >= 2:
            return " ".join(w[: lead + 2])
        if words == 1 and name and len(name[0]) >= ONE_WORD_MIN and name[0].isalpha():
            return " ".join(w[: lead + 1])
        return None

    for words in (2, 1):
        fams: dict[str, list[str]] = defaultdict(list)
        for key in sorted(by_key):
            h = head(key, words) if key not in claimed else None
            if h is not None:
                fams[h].append(key)
        for prefix, keys in sorted(
            fams.items(), key=lambda kv: (-sum(len(by_key[k]) for k in kv[1]), kv[0])
        ):
            keys = [k for k in keys if k not in claimed]
            n_rows = sum(len(by_key[k]) for k in keys)
            if not keys or (len(keys) < FAMILY_MIN_KEYS and n_rows < FAMILY_MIN_ROWS):
                continue
            if len(keys) == 1:
                group("equals", keys[0], keys, None, "prefix")
            else:
                group("starts_with", _common_prefix(keys) or prefix, keys, None, "prefix")

    # 3. Exact history for the keys left: you labelled them alike at least twice.
    for key in sorted(by_key):
        if key in claimed:
            continue
        label = _consistent(hist.get(key, Counter()))
        if label is None:
            continue
        payee_id, category_id = label
        if payee_id is None:
            payee_id = payee_named(key)
        out.append(
            Suggestion(
                "equals",
                key,
                payee_id,
                None,
                category_id,
                "history",
                f"You labelled {sum(hist[key].values())} rows of it {_label_text(names, *label)}",
            )
        )
        claimed.add(key)

    # 4. A lone key Chase files under one mapped category.
    for key in sorted(by_key):
        rows = by_key[key]
        bank = bank_category(rows) if key not in claimed else None
        if bank is None or len(rows) < BANK_MIN_ROWS:
            continue
        out.append(
            Suggestion(
                "equals",
                key,
                payee_named(key),
                None,
                bank,
                "bank",
                f"{len(rows)} rows; Chase files them under one category",
            )
        )

    # Impact on the unprocessed rows, then drop dismissed, empty and duplicate ones.
    final: list[Suggestion] = []
    seen: set[tuple[str, str, str]] = set()
    for sg in out:
        if sg.ident in dismissed or sg.ident in seen:
            continue
        if sg.payee_id is None and sg.payee_name is None and sg.category_id is None:
            continue
        for key in sorted(by_key):
            if _matches(sg.match_op, sg.match_value, key):
                sg.keys.append(key)
                for r in by_key[key]:
                    sg.row_ids.append(r.id)
                    sg.count += 1
                    sg.sum_cents += r.amount_cents
        if not sg.count:
            continue
        for k, c in hist.items():
            if _matches(sg.match_op, sg.match_value, k):
                sg.reviewed_different += sum(
                    n for (p, cat), n in c.items() if _conflicts(sg, p, cat)
                )
        seen.add(sg.ident)
        final.append(sg)
    return sorted(final, key=lambda sg: (-sg.count, -abs(sg.sum_cents), sg.match_value))


# ----------------------------------------------------------------------- database


def resolve_category(candidates: Sequence[str], cats: list[tuple[int, str, str]]) -> int | None:
    """The first candidate naming one of `cats` ((id, group, name)): "Group › Name", a
    unique category name, or a group with a same-named category."""
    for c in candidates:
        if "›" in c:
            g, n = (x.strip().casefold() for x in c.split("›", 1))
            hits = [i for i, gn, cn in cats if gn.casefold() == g and cn.casefold() == n]
        else:
            n = c.strip().casefold()
            hits = [i for i, _, cn in cats if cn.casefold() == n]
            if len(hits) > 1:
                hits = [i for i, gn, cn in cats if cn.casefold() == n and gn.casefold() == n]
        if len(hits) == 1:
            return hits[0]
    return None


def load(session: Session, review_groups: "Sequence[Group] | None" = None) -> list[Suggestion]:
    """Suggestions for the current data. `review_groups`: Review › Groups' groups, when the
    caller already has them."""
    from ledger.labels.service import groups  # noqa: PLC0415
    from ledger.transfers.service import linked_ids  # noqa: PLC0415

    if review_groups is None:
        review_groups = groups(session)
    pool_groups = [g for g in review_groups if not g.transfer_like]
    ids = [i for g in pool_groups for i in g.ids]
    pool = [
        PoolRow(i, k, a, b)
        for i, k, a, b in session.execute(
            select(
                Transaction.id,
                Transaction.normalized_key,
                Transaction.amount_cents,
                Transaction.bank_category,
            )
            .where(Transaction.id.in_(ids))
            .order_by(Transaction.id)
        )
    ]
    linked = linked_ids(session)
    liabilities = set(session.scalars(select(Account.id).where(Account.kind == "liability")))
    split = set(session.scalars(select(TransactionSplit.transaction_id)))
    labeled = [
        Labeled(k, p, c)
        for i, a, k, p, c in session.execute(
            select(
                Transaction.id,
                Transaction.account_id,
                Transaction.normalized_key,
                Transaction.payee_id,
                Transaction.category_id,
            )
            .where(Transaction.label_state == "reviewed", Transaction.dismissed_at.is_(None))
            .order_by(Transaction.id)
        )
        if i not in linked and i not in split and a not in liabilities
    ]
    cats = [
        (i, g, n)
        for i, g, n in session.execute(
            select(Category.id, CategoryGroup.name, Category.name)
            .join(CategoryGroup, CategoryGroup.id == Category.group_id)
            .where(Category.archived.is_(False))
            .order_by(Category.id)
        )
    ]
    payees = dict(session.execute(select(Payee.id, Payee.name)).all())
    names = Names(
        payees=payees,
        categories={i: (n if g == n else f"{g} › {n}") for i, g, n in cats},
        payee_default=dict(session.execute(select(Payee.id, Payee.default_category_id)).all()),
    )
    bank_map = dict(
        session.execute(select(BankCategoryMap.bank_category, BankCategoryMap.category_id)).all()
    )
    # Unmapped and ignored bank categories give nothing.
    bank_map = {b: c for b, c in bank_map.items() if c is not None}
    starters = [Starter(p, n, resolve_category(c, cats)) for p, n, c in MERCHANTS]
    dismissed = {
        (f, o, v.upper())
        for f, o, v in session.execute(
            select(
                RuleSuggestionDismissal.match_field,
                RuleSuggestionDismissal.match_op,
                RuleSuggestionDismissal.match_value,
            )
        )
    }
    return suggest(pool, labeled, names, bank_map, starters, dismissed)


__all__ = ["Labeled", "Names", "PoolRow", "Starter", "Suggestion", "load", "suggest"]
