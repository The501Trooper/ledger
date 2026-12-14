"""Split transactions (FEAT-0007)."""

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ledger.analytics.lines import lines_select
from ledger.models import Category, Transaction, TransactionSplit
from tests.helpers import bank_csv, bank_line, commit, make_account, preview


def _cat(session: Session, name: str) -> int:
    cid = session.scalar(select(Category.id).where(Category.name == name))
    assert cid is not None, name
    return cid


@pytest.fixture
def costco(client: TestClient, session: Session) -> dict[str, int]:
    make_account(client, "0001")
    [p] = preview(
        client,
        (
            "Chase0001_Activity_a.csv",
            bank_csv(
                bank_line("03/05/2026", "COFFEE", "-5.00", balance="815.00"),
                bank_line("03/04/2026", "COSTCO WHSE", "-180.00", balance="820.00"),
            ),
        ),
    )
    commit(client, (p["token"], None))
    tid = session.scalar(select(Transaction.id).where(Transaction.amount_cents == -18000))
    assert tid is not None
    return {
        "costco": tid,
        "groceries": _cat(session, "Groceries"),
        "shopping": _cat(session, "Shopping"),
    }


def test_lines_are_the_parts_of_a_split_charge(session: Session, costco: dict[str, int]) -> None:
    session.add_all(
        [
            TransactionSplit(
                transaction_id=costco["costco"],
                amount_cents=-12000,
                category_id=costco["groceries"],
                sort=0,
            ),
            TransactionSplit(
                transaction_id=costco["costco"],
                amount_cents=-6000,
                category_id=costco["shopping"],
                sort=1,
            ),
        ]
    )
    session.commit()
    lines = lines_select().subquery()
    got = sorted(
        session.execute(select(lines.c.txn_id, lines.c.amount_cents, lines.c.category_id)).all()
    )
    assert [(a, c) for t, a, c in got if t == costco["costco"]] == [
        (-12000, costco["groceries"]),
        (-6000, costco["shopping"]),
    ]
    assert len([1 for t, _, _ in got if t != costco["costco"]]) == 1  # the coffee: one line
    total_lines = session.scalar(select(func.sum(lines.c.amount_cents)))
    assert total_lines == session.scalar(select(func.sum(Transaction.amount_cents)))
    assert date(2026, 3, 4)  # fixture date sanity


def _split(session: Session, costco: dict[str, int]) -> None:
    """Costco -180 = -120 Groceries + -60 Shopping (direct, before the API exists)."""
    session.add_all(
        [
            TransactionSplit(
                transaction_id=costco["costco"],
                amount_cents=-12000,
                category_id=costco["groceries"],
                sort=0,
            ),
            TransactionSplit(
                transaction_id=costco["costco"],
                amount_cents=-6000,
                category_id=costco["shopping"],
                sort=1,
            ),
        ]
    )
    t = session.get(Transaction, costco["costco"])
    assert t is not None
    t.category_id, t.label_state = None, "reviewed"
    session.commit()


def test_analytics_count_the_parts(
    client: TestClient, session: Session, costco: dict[str, int]
) -> None:
    _split(session, costco)
    s = client.get("/api/analytics/summary").json()
    assert (s["spending_cents"], s["uncategorized_count"]) == (-18500, 1)  # only the coffee
    b = client.get("/api/analytics/spending").json()
    nodes = {n["name"]: n["amount_cents"] for n in b["nodes"]}
    assert nodes == {"Food": -12000, "Shopping": -6000, "Uncategorized": -500}
    assert b["total_cents"] == -18500
    trend = {(p["group"], p["amount_cents"]) for p in client.get("/api/analytics/trend").json()}
    assert trend == {("Food", -12000), ("Shopping", -6000), ("Uncategorized", -500)}
    bm = client.get("/api/budgets", params={"month": "2026-03"}).json()
    spent = {r["category"]: r["spent_cents"] for r in bm["rows"]}
    assert (spent["Groceries"], spent["Shopping"]) == (12000, 6000)


def test_tags_count_the_whole_charge_once(
    client: TestClient, session: Session, costco: dict[str, int]
) -> None:
    tag = client.post("/api/tags", json={"name": "bulk"}).json()
    client.post("/api/labels", json={"ids": [costco["costco"]], "add_tag_ids": [tag["id"]]})
    _split(session, costco)
    tags = client.get("/api/analytics/spending").json()["tags"]
    assert [(t["name"], t["amount_cents"], t["count"]) for t in tags] == [("bulk", -18000, 1)]


def test_tags_count_a_split_refund_by_its_lines(
    client: TestClient, session: Session, costco: dict[str, int]
) -> None:
    # BUG-0018: a refund split across expense categories lowers spending; by its sign it
    # used to count as income and vanish from the tag.
    [p] = preview(
        client,
        (
            "Chase0001_Activity_b.csv",
            bank_csv(bank_line("03/06/2026", "AMAZON REFUND", "50.00", balance="865.00")),
        ),
    )
    commit(client, (p["token"], None))
    refund = session.scalar(select(Transaction.id).where(Transaction.amount_cents == 5000))
    tag = client.post("/api/tags", json={"name": "returns"}).json()
    client.post("/api/labels", json={"ids": [refund], "add_tag_ids": [tag["id"]]})
    parts = [
        {"amount_cents": 3000, "category_id": costco["shopping"]},
        {"amount_cents": 2000, "category_id": costco["groceries"]},
    ]
    r = client.put(f"/api/transactions/{refund}/splits", json={"parts": parts})
    assert r.status_code == 200, r.text
    tags = client.get("/api/analytics/spending").json()["tags"]
    assert [(t["name"], t["amount_cents"], t["count"]) for t in tags] == [("returns", 5000, 1)]
    drill = client.get("/api/transactions", params={"tag_id": tag["id"], "kind": "spending"}).json()
    assert drill["totals"]["spending_cents"] == 5000


def test_category_usage_counts_parts(
    client: TestClient, session: Session, costco: dict[str, int]
) -> None:
    _split(session, costco)
    groups = client.get("/api/categories").json()
    usage = {c["id"]: c["usage"] for g in groups for c in g["categories"]}
    assert (usage[costco["groceries"]], usage[costco["shopping"]]) == (1, 1)


def test_deleting_a_category_leaves_its_parts_uncategorized(
    session: Session, costco: dict[str, int]
) -> None:
    _split(session, costco)
    cat = session.get(Category, costco["shopping"])
    session.delete(cat)
    session.commit()
    session.expire_all()
    parts = session.scalars(
        select(TransactionSplit.category_id)
        .where(TransactionSplit.transaction_id == costco["costco"])
        .order_by(TransactionSplit.sort)
    ).all()
    assert parts == [costco["groceries"], None]


@pytest.mark.parametrize(
    "params,ids,spending",
    [
        ({"category_id": "shopping"}, ["costco"], -6000),
        ({"category_group_id": "food"}, ["costco"], -12000),
        ({"uncategorized": "true"}, ["coffee"], -500),
        ({"kind": "spending"}, ["costco", "coffee"], -18500),
        ({}, ["costco", "coffee"], -18500),
    ],
)
def test_grid_drills_count_only_the_matching_parts(
    client: TestClient,
    session: Session,
    costco: dict[str, int],
    params: dict[str, str],
    ids: list[str],
    spending: int,
) -> None:
    _split(session, costco)
    coffee = session.scalar(select(Transaction.id).where(Transaction.amount_cents == -500))
    food = session.scalar(select(Category.group_id).where(Category.id == costco["groceries"]))
    known = {"costco": costco["costco"], "coffee": coffee}
    values = {"shopping": costco["shopping"], "food": food, "true": "true", "spending": "spending"}
    q = {k: values[v] for k, v in params.items()} | {"status": "posted"}
    page = client.get("/api/transactions", params=q).json()
    assert sorted(r["id"] for r in page["items"]) == sorted(known[i] for i in ids)
    assert page["totals"]["spending_cents"] == spending
    assert page["totals"]["count"] == len(ids)  # rows, not parts


def _parts(costco: dict[str, int]) -> list[dict[str, object]]:
    return [
        {"amount_cents": -12000, "category_id": costco["groceries"], "note": "food"},
        {"amount_cents": -6000, "category_id": costco["shopping"], "note": "vacuum bags"},
    ]


def test_split_api_round_trip(client: TestClient, costco: dict[str, int]) -> None:
    r = client.put(f"/api/transactions/{costco['costco']}/splits", json={"parts": _parts(costco)})
    assert r.status_code == 200, r.text
    t = r.json()
    assert (t["category_id"], t["label_state"]) == (None, "reviewed")
    assert [(p["amount_cents"], p["note"]) for p in t["splits"]] == [
        (-12000, "food"),
        (-6000, "vacuum bags"),
    ]
    assert client.get("/api/analytics/summary").json()["uncategorized_count"] == 1
    back = client.delete(f"/api/transactions/{costco['costco']}/splits")
    assert (
        back.status_code == 200 and back.json()["category_id"] == costco["groceries"]
    )  # largest part
    assert back.json()["splits"] == []
    assert client.delete(f"/api/transactions/{costco['costco']}/splits").status_code == 404


@pytest.mark.parametrize(
    "parts,status",
    [
        ([{"amount_cents": -18000, "category_id": None}], 422),  # one part
        (
            [
                {"amount_cents": -10000, "category_id": None},
                {"amount_cents": -6000, "category_id": None},
            ],
            422,
        ),  # sum
        (
            [
                {"amount_cents": -20000, "category_id": None},
                {"amount_cents": 2000, "category_id": None},
            ],
            422,
        ),  # sign
        (
            [
                {"amount_cents": -18000, "category_id": None},
                {"amount_cents": 0, "category_id": None},
            ],
            422,
        ),  # zero
        (
            [
                {"amount_cents": -9000, "category_id": 9999},
                {"amount_cents": -9000, "category_id": None},
            ],
            404,
        ),
    ],
)
def test_split_validation(
    client: TestClient, costco: dict[str, int], parts: list[dict[str, object]], status: int
) -> None:
    assert (
        client.put(
            f"/api/transactions/{costco['costco']}/splits", json={"parts": parts}
        ).status_code
        == status
    )


def test_split_guards(client: TestClient, session: Session, costco: dict[str, int]) -> None:
    client.put(f"/api/transactions/{costco['costco']}/splits", json={"parts": _parts(costco)})
    # a category label skips a split charge and says so (BUG-0018); payee and tags still work
    coffee = session.scalar(select(Transaction.id).where(Transaction.amount_cents == -500))
    r = client.post(
        "/api/labels",
        json={"ids": [costco["costco"], coffee], "category_id": costco["shopping"]},
    )
    assert r.status_code == 200 and r.json()["skipped_split"] == 1
    session.expire_all()
    got = {t.id: t.category_id for t in session.scalars(select(Transaction))}
    assert (got[costco["costco"]], got[coffee]) == (None, costco["shopping"])
    r = client.post("/api/labels", json={"ids": [coffee], "add_tag_ids": []})
    assert r.json()["skipped_split"] == 0
    payee = client.post("/api/payees", json={"name": "Costco"}).json()
    assert (
        client.post(
            "/api/labels", json={"ids": [costco["costco"]], "payee_id": payee["id"]}
        ).status_code
        == 200
    )
    # rules never relabel it, even if handed back to them
    client.post(
        "/api/rules",
        json={"name": "Costco", "match_value": "COSTCO", "set_category_id": costco["groceries"]},
    )
    client.post("/api/labels", json={"ids": [costco["costco"]], "state": "unprocessed"})
    session.expire_all()
    t = session.get(Transaction, costco["costco"])
    assert t is not None and t.category_id is None
    # the category group delete counts parts and leaves them uncategorized
    food = session.scalar(select(Category.group_id).where(Category.id == costco["groceries"]))
    impact = client.get(f"/api/category-groups/{food}/impact").json()
    assert impact["transactions"] == 1
    client.delete(f"/api/category-groups/{food}")
    parts = client.get("/api/transactions", params={"q": "COSTCO"}).json()["items"][0]["splits"]
    assert [p["category_id"] for p in parts] == [None, costco["shopping"]]


def test_pending_and_transfer_rows_cannot_be_split(
    client: TestClient, session: Session, costco: dict[str, int]
) -> None:
    [p] = preview(
        client, ("Chase0001_Activity_b.csv", bank_csv(bank_line("03/06/2026", "HOLD", "-10.00")))
    )
    commit(client, (p["token"], None))
    hold = session.scalar(select(Transaction.id).where(Transaction.status == "pending"))
    parts = [
        {"amount_cents": -500, "category_id": None},
        {"amount_cents": -500, "category_id": None},
    ]
    assert client.put(f"/api/transactions/{hold}/splits", json={"parts": parts}).status_code == 422


def test_the_matcher_never_links_a_split_charge(client: TestClient, session: Session) -> None:
    # Review: a split transfer-type row could be auto-linked later, dropping its spending.
    make_account(client, "0001")
    make_account(client, "0002", kind="savings")
    [p] = preview(
        client,
        (
            "Chase0001_Activity_a.csv",
            bank_csv(
                bank_line(
                    "03/02/2026",
                    "Online Transfer to SAV ...0002 transaction#: 7 03/02",
                    "-50.00",
                    "ACCT_XFER",
                    "950.00",
                )
            ),
        ),
    )
    commit(client, (p["token"], None))
    tid = session.scalar(select(Transaction.id))
    parts = [
        {"amount_cents": -3000, "category_id": None},
        {"amount_cents": -2000, "category_id": None},
    ]
    assert client.put(f"/api/transactions/{tid}/splits", json={"parts": parts}).status_code == 200
    [p2] = preview(
        client,
        (
            "Chase0002_Activity_a.csv",
            bank_csv(
                bank_line(
                    "03/02/2026",
                    "Online Transfer from CHK ...0001 transaction#: 7",
                    "50.00",
                    "ACCT_XFER",
                    "50.00",
                )
            ),
        ),
    )
    commit(client, (p2["token"], None))
    rows = {t["id"]: t for t in client.get("/api/transactions").json()["items"]}
    assert rows[tid]["transfer_id"] is None and len(rows[tid]["splits"]) == 2


def test_label_restore_and_unprocessed_keep_a_split_row_consistent(
    client: TestClient, session: Session, costco: dict[str, int]
) -> None:
    # Review: undo of another label action, or "back to rules", could leave a split row with
    # a category or stuck unprocessed.
    client.put(f"/api/transactions/{costco['costco']}/splits", json={"parts": _parts(costco)})
    snap = {
        "id": costco["costco"],
        "payee_id": None,
        "category_id": costco["groceries"],
        "tag_ids": [],
        "label_state": "auto",
        "rule_id": None,
    }
    client.post("/api/labels/restore", json={"before": [snap]})
    client.post("/api/labels", json={"ids": [costco["costco"]], "state": "unprocessed"})
    session.expire_all()
    t = session.get(Transaction, costco["costco"])
    assert t is not None and (t.category_id, t.label_state) == (None, "reviewed")
