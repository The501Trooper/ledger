"""FEAT-0023: transfer rules label transfers by the accounts they move money between."""

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from ledger.labels.rules import RuleSpec, RuleTxn, rule_matches, validate_rule
from ledger.models import Category, Transaction
from tests.helpers import bank_csv, bank_line, commit, make_account, preview


def _import(client: TestClient, name: str, *lines: str) -> None:
    [p] = preview(client, (name, bank_csv(*lines)))
    [r] = commit(client, (p["token"], None))
    assert r["ok"], r


def _setup(client: TestClient) -> dict[str, int]:
    ids = {
        "chk": make_account(client, "0001"),
        "sav": make_account(client, "0002", kind="savings"),
        "ext": make_account(client, "8106", kind="external"),
    }
    _import(
        client,
        "Chase0001_Activity_a.csv",
        bank_line(
            "03/09/2026",
            "Online Transfer to CHK ...8106 transaction#: 9",
            "-20.00",
            "ACCT_XFER",
            "830.00",
        ),
        bank_line(
            "03/08/2026",
            "Online Transfer to SAV ...0002 transaction#: 333",
            "-50.00",
            "ACCT_XFER",
            "850.00",
        ),
        bank_line("03/04/2026", "CASH MOVE", "-30.00", "MISC_DEBIT", "900.00"),
        bank_line(
            "03/02/2026",
            "Online Transfer to SAV ...0002 transaction#: 111",
            "-50.00",
            "ACCT_XFER",
            "930.00",
        ),
        # savings has no row this early: unpaired, but it names savings
        bank_line(
            "03/01/2026",
            "Online Transfer to SAV ...0002 transaction#: 222",
            "-50.00",
            "ACCT_XFER",
            "980.00",
        ),
        bank_line(
            "02/27/2026",
            "Online Transfer to SAV ...0002 transaction#: 444",
            "-70.00",
            "ACCT_XFER",
            "1030.00",
        ),
    )
    _import(
        client,
        "Chase0002_Activity_a.csv",
        bank_line(
            "03/08/2026",
            "Online Transfer from CHK ...0001 transaction#: 333",
            "50.00",
            "ACCT_XFER",
            "100.00",
        ),
        bank_line(
            "03/02/2026",
            "Online Transfer from CHK ...0001 transaction#: 111",
            "50.00",
            "ACCT_XFER",
            "50.00",
        ),
    )
    return ids


def _cat(session: Session, name: str) -> int:
    cid = session.scalar(select(Category.id).where(Category.name == name))
    assert cid is not None
    return cid


def _rows(session: Session) -> dict[tuple[int, str], Transaction]:
    session.expire_all()
    return {
        (t.account_id, t.raw_description.split("#: ")[-1]): t
        for t in session.scalars(select(Transaction))
    }


def test_matching_is_by_ends_and_transfer_size() -> None:
    spec = RuleSpec(
        1,
        1,
        "normalized_key",
        "contains",
        "",
        transfer_from_account_id=1,
        transfer_to_account_id=2,
        amount_min_cents=5000,
        amount_max_cents=5000,
    )
    assert validate_rule(spec) is None  # the accounts are the condition
    row = RuleTxn(1, 1, -5000, "x", "X", None, transfer=(1, 2))
    assert rule_matches(spec, row)
    assert rule_matches(spec, RuleTxn(2, 2, 5000, "x", "X", None, transfer=(1, 2)))  # other side
    assert not rule_matches(spec, RuleTxn(3, 1, -5000, "x", "X", None, transfer=(2, 1)))
    assert not rule_matches(spec, RuleTxn(4, 1, -7000, "x", "X", None, transfer=(1, 2)))
    assert not rule_matches(spec, RuleTxn(5, 1, -5000, "x", "X", None))  # not a transfer


def test_transfer_rule_labels_both_sides_and_named_rows(
    client: TestClient, session: Session
) -> None:
    ids = _setup(client)
    chk, sav, ext = ids["chk"], ids["sav"], ids["ext"]

    pats = client.get("/api/transfers/patterns").json()
    assert pats[0] | {"last_date": None} == {
        "from_account_id": chk,
        "to_account_id": sav,
        "amount_cents": 5000,
        "count": 3,
        "last_date": None,
        "rule_id": None,
    }  # two pairs and the unpaired row that names savings

    savings = _cat(session, "Dining")  # any category stands in for "Auto Savings"
    body = {
        "name": "Auto savings",
        "match_op": "contains",
        "match_value": "",
        "transfer_from_account_id": chk,
        "transfer_to_account_id": sav,
        "amount_min_cents": 5000,
        "amount_max_cents": 5000,
        "set_category_id": savings,
    }
    impact = client.post(
        "/api/rules/preview", json={k: v for k, v in body.items() if k != "name"}
    ).json()
    assert impact["count"] == 5 and impact["new_label"] == 5
    r = client.post("/api/rules", json=body)
    assert r.status_code == 201, r.text
    rule_id = r.json()["id"]

    rows = _rows(session)
    for key in [(chk, "333"), (sav, "333"), (chk, "111"), (sav, "111"), (chk, "222")]:
        assert (rows[key].label_state, rows[key].category_id) == ("auto", savings), key
    assert rows[(chk, "444")].label_state == "unprocessed"  # $70: another amount
    assert rows[(chk, "9")].label_state == "unprocessed"  # to the external account

    assert client.get("/api/transfers/patterns").json()[0]["rule_id"] == rule_id
    # the labelled unpaired row is accounted for; the $70 one still waits
    unpaired = {u["txn"]["id"] for u in client.get("/api/transfers/unpaired").json()}
    assert rows[(chk, "222")].id not in unpaired and rows[(chk, "444")].id in unpaired

    # an external transfer: labelled while linked, unprocessed again once unlinked
    r = client.post(
        "/api/rules",
        json={
            "name": "To Sam",
            "match_op": "contains",
            "match_value": "",
            "transfer_to_account_id": ext,
            "set_category_id": savings,
        },
    )
    assert r.status_code == 201, r.text
    assert _rows(session)[(chk, "9")].label_state == "auto"
    [link] = [t for t in client.get("/api/transfers").json() if t["external_account_id"] == ext]
    assert client.delete(f"/api/transfers/{link['id']}").status_code == 204
    assert _rows(session)[(chk, "9")].label_state == "unprocessed"
