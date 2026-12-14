"""FEAT-0022: Review › Groups' "Seen before" step and unpaired transfers left to Transfers."""

from datetime import date

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from ledger.models import Category, Payee, Rule, Transaction, TransactionSplit
from tests.helpers import add_rows, make_account


def _cat(session: Session, name: str) -> int:
    cid = session.scalar(select(Category.id).where(Category.name == name))
    assert cid is not None
    return cid


def _payee(session: Session, name: str) -> int:
    p = Payee(name=name)
    session.add(p)
    session.commit()
    return p.id


def _review(client: TestClient, ids: list[int], **labels: int) -> None:
    r = client.post("/api/labels", json={"ids": ids, **labels})
    assert r.status_code == 200, r.text


def _groups(client: TestClient) -> dict[str, dict]:  # type: ignore[type-arg]
    return {g["key"]: g for g in client.get("/api/review/groups").json()}


def test_seen_before_labels_new_rows_and_adds_rules(client: TestClient, session: Session) -> None:
    acct = make_account(client, "0101")
    dining, shopping = _cat(session, "Dining"), _cat(session, "Shopping")
    culvers = _payee(session, "Culver's")
    old = add_rows(
        session,
        acct,
        [(date(2026, 10, 1), "CULVERS", -1001), (date(2026, 10, 8), "CULVERS", -1002)],
    )
    _review(client, old, payee_id=culvers, category_id=dining)
    mixed = add_rows(
        session, acct, [(date(2026, 10, 2), "CHECK", -5001), (date(2026, 10, 3), "CHECK", -5002)]
    )
    _review(client, mixed[:1], category_id=dining)
    _review(client, mixed[1:], category_id=shopping)
    # new rows from the next import
    new = add_rows(
        session,
        acct,
        [(date(2026, 12, 1), "CULVERS", -1003), (date(2026, 12, 9), "CULVERS", -1004)],
    )
    add_rows(session, acct, [(date(2026, 12, 2), "CHECK", -5003)])
    add_rows(session, acct, [(date(2026, 12, 3), "NEW PLACE", -700)])

    g = _groups(client)
    assert g["CULVERS"]["suggestion"] == {
        "payee_id": culvers,
        "category_id": dining,
        "count": 2,
        "consistent": True,
    }
    assert g["CHECK"]["suggestion"]["consistent"] is False  # labelled two ways before
    assert g["NEW PLACE"]["suggestion"] is None

    # only consistent keys with unprocessed rows get a rule; the label is read server-side
    r = client.post("/api/review/known/apply", json={"keys": ["CULVERS", "CHECK", "NEW PLACE"]})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["changed"] == 2 and out["skipped"] == ["CHECK", "NEW PLACE"]
    [rule] = [session.get(Rule, i) for i in out["rule_ids"]]
    assert rule is not None
    assert (
        rule.name,
        rule.match_op,
        rule.match_value,
        rule.set_payee_id,
        rule.set_category_id,
    ) == ("Culver's", "equals", "CULVERS", culvers, dining)
    session.expire_all()
    assert {(session.get(Transaction, i).label_state) for i in new} == {"auto"}  # type: ignore[union-attr]
    assert "CULVERS" not in _groups(client)

    # a later import of the same merchant is labelled by the rule on its own
    later = add_rows(session, acct, [(date(2026, 12, 20), "CULVERS", -1005)])
    client.post("/api/rules/apply")
    session.expire_all()
    assert session.get(Transaction, later[0]).label_state == "auto"  # type: ignore[union-attr]

    # undo deletes the rules; their rows go back to unprocessed, reviewed ones are untouched
    assert (
        client.post("/api/review/known/undo", json={"rule_ids": out["rule_ids"]}).status_code == 204
    )
    session.expire_all()
    assert session.get(Rule, out["rule_ids"][0]) is None
    assert {session.get(Transaction, i).label_state for i in new} == {"unprocessed"}  # type: ignore[union-attr]
    assert {session.get(Transaction, i).label_state for i in old} == {"reviewed"}  # type: ignore[union-attr]


def test_a_split_history_is_not_seen_before(client: TestClient, session: Session) -> None:
    acct = make_account(client, "0102")
    old = add_rows(session, acct, [(date(2026, 10, 1), "AMAZON", -2000)])
    _review(client, old, payee_id=_payee(session, "Amazon"))
    session.add_all(
        [
            TransactionSplit(
                transaction_id=old[0], amount_cents=-1500, category_id=_cat(session, "Dining")
            ),
            TransactionSplit(transaction_id=old[0], amount_cents=-500, category_id=None),
        ]
    )
    session.commit()
    add_rows(session, acct, [(date(2026, 12, 1), "AMAZON", -3000)])
    assert _groups(client)["AMAZON"]["suggestion"]["consistent"] is False
    out = client.post("/api/review/known/apply", json={"keys": ["AMAZON"]}).json()
    assert out == {"rule_ids": [], "changed": 0, "skipped": ["AMAZON"]}


def test_unpaired_transfers_leave_groups_and_say_why(client: TestClient, session: Session) -> None:
    chk = make_account(client, "8101")
    sav = make_account(client, "8102", "savings")
    add_rows(session, chk, [(date(2025, 8, 4), "COFFEE", -400)])  # checking's history starts here
    ids = add_rows(
        session,
        sav,
        [
            (date(2025, 7, 1), "Online Transfer to CHK ...8101 transaction#: 1", -50000),
            (date(2025, 9, 1), "Online Transfer to CHK ...8101 transaction#: 2", -60000),
        ],
        key="ONLINE TRANSFER TO CHK",
    )
    for t in session.scalars(select(Transaction).where(Transaction.id.in_(ids))):
        t.bank_type = "ACCT_XFER"
    session.commit()

    assert "ONLINE TRANSFER TO CHK" not in _groups(client)
    s = client.get("/api/transfers/summary").json()
    assert s["unpaired"] == 2
    # only the July row predates checking's first row
    assert s["before_history"] == [{"account_id": chk, "first_date": "2025-08-04", "count": 1}]
    # the Groups badge counts only what Groups lists (the COFFEE row)
    p = client.get("/api/review/progress").json()
    assert (p["unprocessed"], p["in_groups"]) == (3, 1)
