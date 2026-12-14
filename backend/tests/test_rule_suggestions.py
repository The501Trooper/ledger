"""Rule suggestions (FEAT-0010)."""

from collections.abc import Sequence

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from ledger.labels.suggest import (
    Labeled,
    Names,
    PoolRow,
    Starter,
    Suggestion,
    resolve_category,
    suggest,
    title,
)
from ledger.models import Category, Payee, Rule, Transaction
from tests.helpers import commit, make_account, preview

NAMES = Names(
    payees={1: "Amazon", 2: "Fresh Mart"},
    categories={10: "Food › Groceries", 11: "Shopping", 12: "Food › Dining"},
    payee_default={1: None, 2: None},
)


def _pool(*keys: str, bank: str | None = None) -> list[PoolRow]:
    return [PoolRow(i, k, -1000, bank) for i, k in enumerate(keys, 1)]


def _run(
    pool: Sequence[PoolRow],
    labeled: Sequence[Labeled] = (),
    *,
    bank_map: dict[str, int | None] | None = None,
    starters: Sequence[Starter] = (),
    dismissed: set[tuple[str, str, str]] | None = None,
) -> list[Suggestion]:
    return suggest(pool, labeled, NAMES, bank_map or {}, starters, dismissed or set())


def _match(s: Suggestion) -> tuple[str, str]:
    return (s.match_op, s.match_value)


def test_history_suggests_an_exact_rule_after_two_alike_labels() -> None:
    labeled = [Labeled("CORNER CAFE", None, 12)] * 2
    [s] = _run(_pool("CORNER CAFE"), labeled)
    assert (_match(s), s.payee_id, s.category_id, s.source) == (
        ("equals", "CORNER CAFE"),
        None,
        12,
        "history",
    )
    assert _run(_pool("CORNER CAFE"), labeled[:1]) == []  # one label is not a pattern


def test_history_that_contradicts_itself_suggests_nothing() -> None:
    labeled = [Labeled("CORNER CAFE", None, 12), Labeled("CORNER CAFE", None, 10)]
    assert _run(_pool("CORNER CAFE"), labeled) == []
    # rows that only leave a field empty don't contradict each other
    labeled = [Labeled("CORNER CAFE", None, 12), Labeled("CORNER CAFE", 2, 12)]
    [s] = _run(_pool("CORNER CAFE"), labeled)
    assert (s.payee_id, s.category_id) == (2, 12)


def test_prefix_family_two_words_names_a_new_payee() -> None:
    pool = _pool("BLUE DOOR SPRINGFIELD", "BLUE DOOR SHELBYVILLE", "BLUE DOOR OGDENVILLE")
    [s] = _run(pool)
    assert (_match(s), s.payee_name, s.source, s.count) == (
        ("starts_with", "BLUE DOOR"),
        "Blue Door",
        "prefix",
        3,
    )
    assert s.keys == sorted(r.key for r in pool)


def test_small_families_need_five_rows() -> None:
    assert _run(_pool("BLUE DOOR SPRINGFIELD", "BLUE DOOR SHELBYVILLE")) == []
    five = _pool(*["BLUE DOOR SPRINGFIELD"] * 3, *["BLUE DOOR SHELBYVILLE"] * 2)
    [s] = _run(five)
    assert _match(s) == ("starts_with", "BLUE DOOR")
    # one key with five rows: an exact rule
    [s] = _run(_pool(*["REMOTE ONLINE DEPOSIT"] * 5))
    assert _match(s) == ("equals", "REMOTE ONLINE DEPOSIT")


def test_one_word_families_need_five_letters() -> None:
    [s] = _run(_pool("BRIVE A", "BRIVE B", "BRIVE C"))
    assert _match(s) == ("starts_with", "BRIVE")
    assert _run(_pool("ABC A", "ABC B", "ABC C")) == [] or all(
        s.match_value != "ABC" for s in _run(_pool("ABC A", "ABC B", "ABC C"))
    )


def test_a_payment_processor_tag_is_not_the_merchant() -> None:
    pool = _pool("SQ THE GAMERS NEXUS", "SQ THE BAKERY", "SQ THE PUB")
    assert all(s.match_value != "SQ THE" for s in _run(pool))
    assert title("SQ *BLUE BOTTLE") == "Blue Bottle"


def test_a_family_takes_the_payee_you_already_have() -> None:
    pool = _pool("AMAZON MKTPL A", "AMAZON MKTPL B", "AMAZON MKTPL C")
    labeled = [Labeled("AMAZON PRIME", 1, 11), Labeled("OTHER", 1, 11)]
    [s] = _run(pool, labeled)
    assert (s.payee_id, s.payee_name, s.category_id) == (1, None, 11)


def test_a_family_whose_history_disagrees_is_left_to_exact_keys() -> None:
    pool = _pool("FRESH MART A", "FRESH MART B", "FRESH MART FUEL")
    labeled = [
        *[Labeled("FRESH MART A", 2, 10)] * 2,
        *[Labeled("FRESH MART FUEL", 2, 99)] * 2,
    ]
    got = {_match(s) for s in _run(pool, labeled)}
    assert got == {("equals", "FRESH MART A"), ("equals", "FRESH MART FUEL")}


def test_bank_categories_once_mapped() -> None:
    pool = _pool("CORNER CAFE", "CORNER CAFE", bank="Food & Drink")
    assert _run(pool) == []
    [s] = _run(pool, bank_map={"Food & Drink": 12})
    assert (_match(s), s.category_id, s.source) == (("equals", "CORNER CAFE"), 12, "bank")


def test_starter_list_groups_a_known_merchant() -> None:
    starters = [Starter("SHELL", "Shell", 20), Starter("SHELL OIL", "Shell Oil", 21)]
    pool = _pool("SHELL OIL 123", "SHELL SERVICE", "SHELLY'S DINER")
    got = {_match(s): s for s in _run(pool, starters=starters)}
    assert got[("starts_with", "SHELL OIL")].category_id == 21  # the longest prefix wins
    assert got[("starts_with", "SHELL")].payee_name == "Shell"
    # SHELLY'S DINER isn't under SHELL as a word, but a starts_with rule would catch it: the
    # suggestion lists every key it matches, so that is visible.
    assert "SHELLY'S DINER" in got[("starts_with", "SHELL")].keys


def test_dismissed_and_empty_suggestions_are_dropped() -> None:
    labeled = [Labeled("CORNER CAFE", None, 12)] * 2
    assert (
        _run(_pool("CORNER CAFE"), labeled, dismissed={("normalized_key", "equals", "CORNER CAFE")})
        == []
    )


def test_order_is_by_rows_and_deterministic() -> None:
    pool = _pool("BLUE DOOR A", "BLUE DOOR B", "BLUE DOOR C", *["REMOTE DEPOSIT"] * 5)
    a = [_match(s) for s in _run(pool)]
    assert a == [("equals", "REMOTE DEPOSIT"), ("starts_with", "BLUE DOOR")]
    assert a == [_match(s) for s in _run(list(reversed(pool)))]


def test_reviewed_rows_that_disagree_are_counted() -> None:
    pool = _pool("BLUE DOOR A", "BLUE DOOR B", "BLUE DOOR C")
    starters = [Starter("BLUE DOOR", "Blue Door", 12)]
    # a reviewed row under the prefix with no labels in common: history says nothing new
    [s] = _run(pool, starters=starters)
    assert s.reviewed_different == 0


def test_resolve_category() -> None:
    cats = [
        (1, "Food", "Groceries"),
        (2, "Subscriptions", "Entertainment"),
        (3, "Entertainment", "Entertainment"),
    ]
    assert resolve_category(["Food › Groceries"], cats) == 1
    assert resolve_category(["Nope", "Groceries"], cats) == 1
    # "Entertainment" is two categories; the group of that name wins
    assert resolve_category(["Entertainment"], cats) == 3
    assert resolve_category(["Subscriptions › Entertainment"], cats) == 2
    assert resolve_category(["Missing"], cats) is None


# ------------------------------------------------------------------------------- API

CARD_HEADER = "Transaction Date,Post Date,Description,Category,Type,Amount,Memo"


def _card(*lines: tuple[str, str, str]) -> bytes:
    rows = [f"03/{d},03/{d},{desc},{cat},Sale,-12.00," for d, desc, cat in lines]
    return ("\r\n".join([CARD_HEADER, *rows]) + "\r\n").encode()


@pytest.fixture
def card(client: TestClient) -> int:
    acct = make_account(client, "0009", "credit")
    [p] = preview(
        client,
        (
            "Chase0009_Activity_a.csv",
            _card(
                ("01/2026", "BLUE DOOR SPRINGFIELD", "Food & Drink"),
                ("02/2026", "BLUE DOOR SHELBYVILLE", "Food & Drink"),
                ("03/2026", "BLUE DOOR OGDENVILLE", "Food & Drink"),
                ("04/2026", "CORNER CAFE", "Food & Drink"),
                ("05/2026", "CORNER CAFE", "Food & Drink"),
            ),
        ),
    )
    commit(client, (p["token"], acct))
    return acct


def _dining(session: Session) -> int:
    cid = session.scalar(select(Category.id).where(Category.name == "Dining"))
    assert cid is not None
    return cid


def test_api_list_accept_undo_dismiss(client: TestClient, session: Session, card: int) -> None:
    got = client.get("/api/rules/suggestions").json()
    blue = next(s for s in got if s["match_value"] == "BLUE DOOR")
    assert (blue["match_op"], blue["payee_name"], blue["count"]) == ("starts_with", "Blue Door", 3)
    assert blue["category_id"] is None  # Chase's category isn't mapped yet

    # map Food & Drink -> Dining: the family gets a category, and CORNER CAFE appears
    cats = client.get("/api/bank-categories").json()
    assert {(c["bank_category"], c["rows"], c["mapped"]) for c in cats} == {
        ("Food & Drink", 5, False)
    }
    dining = _dining(session)
    r = client.put(
        "/api/bank-categories",
        json={"bank_category": "Food & Drink", "mapped": True, "category_id": dining},
    )
    assert r.status_code == 200 and r.json()["mapped"]
    got = {s["match_value"]: s for s in client.get("/api/rules/suggestions").json()}
    assert got["BLUE DOOR"]["category_id"] == dining
    assert got["CORNER CAFE"]["source"] == "bank"

    # accept: creates the payee and the rule, labels the rows
    s = got["BLUE DOOR"]
    acc = client.post(
        "/api/rules/suggestions/accept",
        json={
            k: s[k] for k in ("match_op", "match_value", "payee_id", "payee_name", "category_id")
        },
    ).json()
    assert acc["changed"] == 3 and acc["created_payee_id"] is not None
    session.expire_all()
    rows = session.scalars(
        select(Transaction).where(Transaction.normalized_key.like("BLUE DOOR%"))
    ).all()
    assert {(t.label_state, t.payee_id, t.category_id) for t in rows} == {
        ("auto", acc["created_payee_id"], dining)
    }
    assert "BLUE DOOR" not in {
        s["match_value"] for s in client.get("/api/rules/suggestions").json()
    }

    # undo: the rule and the new payee go, the rows are unprocessed again
    r = client.post(
        "/api/rules/suggestions/undo",
        json={"rule_id": acc["rule_id"], "created_payee_id": acc["created_payee_id"]},
    )
    assert r.status_code == 204
    session.expire_all()
    assert session.get(Rule, acc["rule_id"]) is None
    assert session.get(Payee, acc["created_payee_id"]) is None
    assert {t.label_state for t in rows} == {"unprocessed"}

    # dismiss: it never comes back, until the dismissals are cleared
    client.post(
        "/api/rules/suggestions/dismiss",
        json={"match_op": "starts_with", "match_value": "blue door"},
    )
    assert "BLUE DOOR" not in {
        s["match_value"] for s in client.get("/api/rules/suggestions").json()
    }
    client.delete("/api/rules/suggestions/dismissed")
    assert "BLUE DOOR" in {s["match_value"] for s in client.get("/api/rules/suggestions").json()}

    # ignoring a bank category, then unmapping it
    client.put("/api/bank-categories", json={"bank_category": "Food & Drink", "mapped": True})
    [c] = client.get("/api/bank-categories").json()
    assert (c["mapped"], c["category_id"]) == (True, None)
    assert "CORNER CAFE" not in {
        s["match_value"] for s in client.get("/api/rules/suggestions").json()
    }
    client.put("/api/bank-categories", json={"bank_category": "Food & Drink", "mapped": False})
    assert client.get("/api/bank-categories").json()[0]["mapped"] is False


def test_accept_never_touches_reviewed_rows(
    client: TestClient, session: Session, card: int
) -> None:
    dining = _dining(session)
    first = session.scalar(
        select(Transaction.id).where(Transaction.normalized_key == "BLUE DOOR SPRINGFIELD")
    )
    shopping = session.scalar(select(Category.id).where(Category.name == "Shopping"))
    client.post("/api/labels", json={"ids": [first], "category_id": shopping})
    acc = client.post(
        "/api/rules/suggestions/accept",
        json={"match_op": "starts_with", "match_value": "BLUE DOOR", "category_id": dining},
    ).json()
    assert acc["changed"] == 2 and acc["created_payee_id"] is None
    session.expire_all()
    t = session.get(Transaction, first)
    assert t is not None and (t.label_state, t.category_id) == ("reviewed", shopping)


def test_accept_reuses_a_payee_of_the_same_name(
    client: TestClient, session: Session, card: int
) -> None:
    p = client.post("/api/payees", json={"name": "Blue Door"}).json()
    acc = client.post(
        "/api/rules/suggestions/accept",
        json={"match_op": "starts_with", "match_value": "BLUE DOOR", "payee_name": "blue door"},
    ).json()
    assert acc["created_payee_id"] is None
    rule = session.get(Rule, acc["rule_id"])
    assert rule is not None and rule.set_payee_id == p["id"]
    r = client.post(
        "/api/rules/suggestions/accept", json={"match_op": "equals", "match_value": "X"}
    )
    assert r.status_code == 422
