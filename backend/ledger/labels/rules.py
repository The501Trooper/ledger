"""Pure rule matching (spec §6). No DB access; see service.py for persistence.

Matching is case-insensitive. `raw_description` is compared with whitespace collapsed,
since Chase pads descriptions with runs of spaces. Rules are evaluated by (priority, id)
and the first enabled match wins.

Regex rules use the `regex` package with a per-search timeout: a pattern with
catastrophic backtracking is rejected on save (probed against worst-case strings) and,
if one is ever stored, it times out, is remembered as slow, and simply never matches,
so it can't hang startup, an import commit or a preview.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import lru_cache

import regex

from ledger.models import RULE_FIELDS, RULE_OPS
from ledger.money import collapse_ws

MAX_PATTERN = 300
REGEX_TIMEOUT = 0.05  # seconds per search
# Worst-case inputs for backtracking (repeated chars ending in a non-matching char).
_PROBES = ("a" * 40 + "!", "1" * 40 + "!", "a " * 20 + "!", "A" * 40, " " * 40 + "!")
_SLOW: set[str] = set()  # patterns that timed out; treated as never matching


@dataclass(frozen=True)
class RuleSpec:
    id: int
    priority: int
    match_field: str
    match_op: str
    match_value: str
    enabled: bool = True
    account_id: int | None = None
    bank_type: str | None = None
    amount_min_cents: int | None = None
    amount_max_cents: int | None = None
    transfer_from_account_id: int | None = None
    transfer_to_account_id: int | None = None
    set_payee_id: int | None = None
    set_category_id: int | None = None
    add_tag_ids: tuple[int, ...] = field(default=())


@dataclass(frozen=True)
class RuleTxn:
    id: int
    account_id: int
    amount_cents: int
    raw_description: str
    normalized_key: str
    bank_type: str | None
    # (from account, to account) of the transfer this row is a side of (FEAT-0023), or None.
    transfer: tuple[int | None, int | None] | None = None


@lru_cache(maxsize=256)
def _regex(pattern: str) -> regex.Pattern[str]:
    return regex.compile(pattern, regex.IGNORECASE | regex.VERSION0)


def _search(pattern: str, text: str) -> tuple[int, int] | None:
    """Span of the first match, or None (also for invalid or too-slow patterns)."""
    if pattern in _SLOW:
        return None
    try:
        m = _regex(pattern).search(text, timeout=REGEX_TIMEOUT)
    except regex.error:
        return None
    except TimeoutError:
        _SLOW.add(pattern)
        return None
    return m.span() if m else None


def validate_rule(spec: RuleSpec) -> str | None:
    """Return a human-readable error, or None when the rule is usable."""
    if spec.match_field not in RULE_FIELDS:
        return f"Unknown match field {spec.match_field!r}"
    if spec.match_op not in RULE_OPS:
        return f"Unknown match op {spec.match_op!r}"
    if len(spec.match_value) > MAX_PATTERN:
        return f"Pattern must be at most {MAX_PATTERN} characters"
    has_condition = (
        spec.account_id is not None
        or spec.bank_type is not None
        or spec.amount_min_cents is not None
        or spec.amount_max_cents is not None
        or is_transfer_rule(spec)
    )
    if not spec.match_value.strip() and not has_condition:
        return "A rule needs a pattern or a condition (account, type, amount or transfer)"
    if spec.match_op == "regex":
        try:
            compiled = _regex(spec.match_value)
        except regex.error as e:
            return f"Invalid regex: {e}"
        try:
            for probe in _PROBES:
                compiled.search(probe, timeout=REGEX_TIMEOUT)
        except TimeoutError:
            _SLOW.add(spec.match_value)
            return "Regex is too slow (catastrophic backtracking); simplify nested repeats"
    if (
        spec.amount_min_cents is not None
        and spec.amount_max_cents is not None
        and spec.amount_min_cents > spec.amount_max_cents
    ):
        return "Amount minimum is above the maximum"
    return None


def field_text(spec: RuleSpec, txn: RuleTxn) -> str:
    """The text a rule's pattern is matched against."""
    if spec.match_field == "raw_description":
        return collapse_ws(txn.raw_description)
    return txn.normalized_key


def match_span(spec: RuleSpec, txn: RuleTxn) -> tuple[int, int] | None:
    """Where the pattern matches in field_text(), ignoring conditions; None if it doesn't."""
    text = field_text(spec, txn)
    value = spec.match_value
    if spec.match_op == "regex":
        return _search(value, text)
    hay, needle = text.upper(), value.upper()
    if spec.match_op == "starts_with":
        return (0, len(needle)) if hay.startswith(needle) else None
    if spec.match_op == "equals":
        return (0, len(hay)) if hay == needle.strip() else None
    i = hay.find(needle)
    return (i, i + len(needle)) if i >= 0 else None


def is_transfer_rule(spec: RuleSpec) -> bool:
    return spec.transfer_from_account_id is not None or spec.transfer_to_account_id is not None


def rule_matches(spec: RuleSpec, txn: RuleTxn) -> bool:
    if not spec.enabled:
        return False
    if spec.account_id is not None and spec.account_id != txn.account_id:
        return False
    if spec.bank_type is not None and spec.bank_type.upper() != (txn.bank_type or "").upper():
        return False
    amount = txn.amount_cents
    if is_transfer_rule(spec):
        # Both sides of a matching transfer; the amount is the transfer's size.
        if txn.transfer is None:
            return False
        src, dst = txn.transfer
        if spec.transfer_from_account_id not in (None, src):
            return False
        if spec.transfer_to_account_id not in (None, dst):
            return False
        amount = abs(amount)
    if spec.amount_min_cents is not None and amount < spec.amount_min_cents:
        return False
    if spec.amount_max_cents is not None and amount > spec.amount_max_cents:
        return False
    return match_span(spec, txn) is not None


def ordered(rules: Iterable[RuleSpec]) -> list[RuleSpec]:
    return sorted(rules, key=lambda r: (r.priority, r.id))


def first_match(rules: Iterable[RuleSpec], txn: RuleTxn) -> RuleSpec | None:
    return next((r for r in ordered(rules) if rule_matches(r, txn)), None)
