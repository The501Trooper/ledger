"""Pure rule matching (spec §6). No DB."""

import time

import pytest

from ledger.labels.rules import RuleSpec, RuleTxn, first_match, match_span, validate_rule

TXN = RuleTxn(
    id=1,
    account_id=7,
    amount_cents=-4210,
    raw_description="FRESH MART #5001 555-555-0101 IL           10/07",
    normalized_key="FRESH MART",
    bank_type="DEBIT_CARD",
)


def spec(**kw: object) -> RuleSpec:
    base: dict[str, object] = {
        "id": 1,
        "priority": 1,
        "match_field": "normalized_key",
        "match_op": "starts_with",
        "match_value": "FRESH",
    }
    base.update(kw)
    return RuleSpec(**base)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("field", "op", "value", "hit"),
    [
        ("normalized_key", "starts_with", "fresh", True),
        ("normalized_key", "starts_with", "MART", False),
        ("normalized_key", "contains", "mart", True),
        ("normalized_key", "equals", "fresh mart", True),
        ("normalized_key", "equals", "FRESH", False),
        ("normalized_key", "regex", r"^FRESH\s+MA", True),
        ("raw_description", "contains", "#5001 555", True),
        ("raw_description", "starts_with", "FRESH MART #5001", True),
        ("raw_description", "equals", "FRESH MART", False),
        ("raw_description", "regex", r"IL 10/\d\d$", True),
        ("raw_description", "contains", "", True),
    ],
)
def test_ops_on_both_fields(field: str, op: str, value: str, hit: bool) -> None:
    rule = spec(match_field=field, match_op=op, match_value=value)
    assert (first_match([rule], TXN) is rule) is hit


def test_raw_description_whitespace_is_collapsed() -> None:
    assert first_match(
        [spec(match_field="raw_description", match_op="contains", match_value="IL 10/07")], TXN
    )


@pytest.mark.parametrize(
    ("cond", "hit"),
    [
        ({"account_id": 7}, True),
        ({"account_id": 8}, False),
        ({"bank_type": "debit_card"}, True),
        ({"bank_type": "ACH_CREDIT"}, False),
        ({"amount_min_cents": -4210, "amount_max_cents": -4210}, True),
        ({"amount_min_cents": -4209}, False),
        ({"amount_max_cents": -4211}, False),
        ({"amount_min_cents": -10000, "amount_max_cents": 0}, True),
    ],
)
def test_conditions(cond: dict[str, object], hit: bool) -> None:
    rule = spec(**cond)
    assert (first_match([rule], TXN) is rule) is hit


def test_disabled_rule_is_skipped() -> None:
    assert first_match([spec(enabled=False)], TXN) is None


def test_priority_then_id_wins() -> None:
    a = spec(id=5, priority=2)
    b = spec(id=9, priority=1)
    c = spec(id=3, priority=1)
    assert first_match([a, b, c], TXN) is c


def test_match_span_points_at_matched_text() -> None:
    rule = spec(match_field="raw_description", match_op="contains", match_value="mart")
    assert match_span(rule, TXN) == (6, 10)
    assert match_span(spec(match_value="WALMART"), TXN) is None


@pytest.mark.parametrize(
    ("kw", "error"),
    [
        ({"match_op": "regex", "match_value": "(unclosed"}, "Invalid regex"),
        ({"match_op": "regex", "match_value": "a" * 301}, "at most 300"),
        ({"match_value": ""}, "needs a pattern or a condition"),
        ({"match_value": "  "}, "needs a pattern or a condition"),
        ({"amount_min_cents": 10, "amount_max_cents": 5}, "minimum is above"),
        ({"match_field": "payee"}, "match field"),
        ({"match_op": "like"}, "match op"),
    ],
)
def test_validate_rule_errors(kw: dict[str, object], error: str) -> None:
    msg = validate_rule(spec(**kw))
    assert msg is not None and error in msg


def test_validate_rule_ok() -> None:
    assert validate_rule(spec()) is None
    assert validate_rule(spec(match_value="", bank_type="FEE_TRANSACTION")) is None


# Review finding: catastrophic backtracking must never hang the server.
SLOW_TXN = RuleTxn(1, 7, -100, "a" * 40 + "!", "A" * 40, None)


@pytest.mark.parametrize("pattern", [r"(.+)+Z", r"^(\w+\s?)*$", r"(a|aa)+$"])
def test_pathological_regex_is_fast_or_rejected(pattern: str) -> None:
    rule = spec(match_field="raw_description", match_op="regex", match_value=pattern)
    t = time.perf_counter()
    for _ in range(50):  # a stored rule over many rows
        first_match([rule], SLOW_TXN)
        first_match([rule], TXN)
    assert time.perf_counter() - t < 1.0


def test_validate_rejects_slow_regex() -> None:
    msg = validate_rule(spec(match_op="regex", match_value=r"(a|aa)+$"))
    assert msg is not None and "too slow" in msg
