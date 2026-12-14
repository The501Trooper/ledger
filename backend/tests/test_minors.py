"""Backend minors batch (plan 2026-10-09-backend-minors)."""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert, select
from sqlalchemy.orm import Session

from ledger.analytics import service as analytics
from ledger.analytics.service import Filters
from ledger.models import Account, Import, Tag, Transaction, TransactionTag


def test_tag_breakdown_survives_a_long_history(session: Session) -> None:
    # BUG-0005: IN (every counted id) exceeded SQLite's bound-parameter limit.
    acct = Account(last4="0001", name="A", kind="checking")
    session.add(acct)
    session.flush()
    imp = Import(
        account_id=acct.id,
        original_filename="x.csv",
        stored_path="x",
        sha256="0" * 64,
        parser="chase_bank",
        rows_total=0,
        rows_new=0,
        rows_duplicate=0,
        rows_pending_updated=0,
        warnings=[],
    )
    session.add(imp)
    session.flush()
    start = date(2000, 1, 1)
    session.execute(
        insert(Transaction),
        [
            {
                "account_id": acct.id,
                "import_id": imp.id,
                "posted_date": start + timedelta(days=i // 10),
                "raw_description": "X",
                "amount_cents": -100,
                "dedupe_key": f"k{i}",
                "normalized_key": "X",
                "status": "posted",
                "row_index": i,
            }
            for i in range(40_000)
        ],
    )
    tag = Tag(name="fun")
    session.add(tag)
    session.flush()
    first = session.scalar(select(Transaction.id).order_by(Transaction.id))
    session.add(TransactionTag(transaction_id=first, tag_id=tag.id))
    session.commit()
    b = analytics.spending(session, Filters())
    assert [(t.name, t.count, t.amount_cents) for t in b.tags] == [("fun", 1, -100)]


def _bank(client: TestClient, *lines: str) -> None:
    from tests.helpers import bank_csv, commit, make_account, preview

    make_account(client, "0001")
    [p] = preview(client, ("Chase0001_Activity_a.csv", bank_csv(*lines)))
    [r] = commit(client, (p["token"], None))
    assert r["ok"], r


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/payees", {"name": "   "}),
        ("/api/tags", {"name": " \t "}),
        ("/api/category-groups", {"name": "  ", "kind": "expense"}),
        ("/api/rules", {"name": "  ", "match_value": "X", "set_category_id": 4}),
    ],
)
def test_whitespace_names_are_rejected(client: TestClient, path: str, body: dict) -> None:  # type: ignore[type-arg]
    # BUG-0004: names that were only whitespace were stored as "".
    assert client.post(path, json=body).status_code == 422


def test_names_are_trimmed(client: TestClient) -> None:
    assert client.post("/api/payees", json={"name": "  Spotify "}).json()["name"] == "Spotify"


def test_undo_after_the_payee_was_deleted_maps_it_to_none(client: TestClient) -> None:
    # BUG-0004: restoring a snapshot whose payee was deleted gave a 500 (FK error).
    from tests.helpers import bank_line

    _bank(client, bank_line("03/02/2026", "SHOP", "-1.00", balance="9.00"))
    [t] = client.get("/api/transactions").json()["items"]
    p = client.post("/api/payees", json={"name": "Shop"}).json()["id"]
    before = client.post("/api/labels", json={"ids": [t["id"]], "payee_id": p}).json()["before"]
    after = client.post("/api/labels", json={"ids": [t["id"]], "payee_id": None}).json()["before"]
    assert client.delete(f"/api/payees/{p}").status_code == 204
    r = client.post("/api/labels/restore", json={"before": after})
    assert r.status_code == 204, r.text
    [t] = client.get("/api/transactions").json()["items"]
    assert t["payee_id"] is None
    assert before  # the first snapshot is unused; kept to show the sequence


def test_undo_reapplies_rules(client: TestClient) -> None:
    # BUG-0004: rows restored to unprocessed sat unprocessed until the next import even
    # though a rule saved meanwhile matches them.
    from tests.helpers import bank_line

    _bank(client, bank_line("03/02/2026", "ZED CAFE", "-1.00", balance="9.00"))
    [t] = client.get("/api/transactions").json()["items"]
    groceries = next(
        c["id"]
        for g in client.get("/api/categories").json()
        for c in g["categories"]
        if c["name"] == "Groceries"
    )
    before = client.post("/api/labels", json={"ids": [t["id"]], "category_id": groceries}).json()[
        "before"
    ]
    r = client.post(
        "/api/rules",
        json={
            "name": "Zed",
            "match_field": "raw_description",
            "match_op": "contains",
            "match_value": "ZED",
            "set_category_id": groceries,
        },
    )
    assert r.status_code == 201, r.text
    assert client.post("/api/labels/restore", json={"before": before}).status_code == 204
    [t] = client.get("/api/transactions").json()["items"]
    assert (t["label_state"], t["category_id"]) == ("auto", groceries)


def test_deleting_an_import_lets_its_partner_auto_link_again(client: TestClient) -> None:
    # BUG-0003: the surviving side of a hand-linked pair stayed transfer_manual, so the
    # corrected file re-imported later never auto-linked (it showed as unpaired).
    from tests.helpers import bank_csv, bank_line, commit, make_account, preview

    make_account(client, "0001")
    make_account(client, "0002", kind="savings")
    out = bank_line(
        "03/02/2026",
        "Online Transfer to SAV ...0002 transaction#: 7 03/02",
        "-50.00",
        "ACCT_XFER",
        "950.00",
    )
    inn = bank_line(
        "03/02/2026",
        "Online Transfer from CHK ...0001 transaction#: 7",
        "50.00",
        "ACCT_XFER",
        "1050.00",
    )

    def imp(name: str, line: str) -> int:
        [p] = preview(client, (name, bank_csv(line)))
        [r] = commit(client, (p["token"], None))
        assert r["ok"], r
        return int(r["import"]["id"])

    imp("Chase0001_Activity_a.csv", out)
    b = imp("Chase0002_Activity_a.csv", inn)
    [tr] = client.get("/api/transfers").json()
    a_id, b_id = tr["from_txn"]["id"], tr["to_txn"]["id"]
    assert client.delete(f"/api/transfers/{tr['id']}").status_code == 204  # unlink
    r = client.post("/api/transfers", json={"txn_id": a_id, "counterpart_id": b_id})
    assert r.status_code == 201, r.text  # linked by hand: both sides manual
    assert client.delete(f"/api/imports/{b}").status_code == 204
    imp("Chase0002_Activity_a.csv", inn)  # the same file again
    [tr] = client.get("/api/transfers").json()
    assert tr["method"] == "txn_id" and tr["from_txn"]["id"] == a_id


def _groceries(client: TestClient) -> int:
    return next(
        c["id"]
        for g in client.get("/api/categories").json()
        for c in g["categories"]
        if c["name"] == "Groceries"
    )


@pytest.mark.parametrize(
    "month", ["2026-10%0A", "0000-05", "2026-1", "%D9%A2%D9%A0%D9%A2%D9%A6-10"]
)
def test_bad_months_are_rejected_not_stored(client: TestClient, month: str) -> None:
    # BUG-0007: "2026-10\n" was stored; year 0 was a 500.
    g = _groceries(client)
    assert client.get(f"/api/budgets?month={month}").status_code == 422
    assert client.put(f"/api/budgets/{month}/{g}", json={"amount_cents": 1}).status_code == 422


def test_huge_budget_is_rejected(client: TestClient) -> None:
    g = _groceries(client)
    r = client.put(f"/api/budgets/2026-01/{g}", json={"amount_cents": 10**19})
    assert r.status_code == 422


def test_copy_previous_tolerates_a_concurrent_copy(
    client: TestClient, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    # BUG-0007: a double-clicked Copy raced into the unique constraint (500).
    from ledger.analytics import budgets

    g = _groceries(client)
    budgets.set_budget(session, g, "2025-12", 6000)
    budgets.copy_previous(session, "2026-01")  # the other click got there first
    real = budgets._budgets
    monkeypatch.setattr(  # this click read "nothing yet" just before that
        budgets, "_budgets", lambda s, m, g=None: {} if m == "2026-01" else real(s, m, g)
    )
    budgets.copy_previous(session, "2026-01")
    monkeypatch.undo()
    assert budgets._budgets(session, "2026-01") == {g: 6000}


def test_refund_only_category_is_not_flagged_unbudgeted(client: TestClient) -> None:
    # BUG-0007: a category with only a refund (spent < 0) got the "unbudgeted" flag.
    from tests.helpers import bank_line

    _bank(client, bank_line("01/12/2026", "FRESH MART REFUND", "10.00", "MISC_CREDIT", "9.00"))
    [t] = client.get("/api/transactions").json()["items"]
    client.post("/api/labels", json={"ids": [t["id"]], "category_id": _groceries(client)})
    [row] = client.get("/api/budgets", params={"month": "2026-01"}).json()["rows"]
    assert (row["spent_cents"], row["state"]) == (-1000, "under")


def test_balances_one_sided_range_keeps_start_before_end(client: TestClient) -> None:
    # BUG-0006: only `end` before the data returned start > end.
    from tests.helpers import bank_line

    _bank(client, bank_line("01/05/2026", "A", "-1.00", balance="9.00"))
    b = client.get("/api/analytics/balances", params={"end": "2025-12-31"}).json()
    assert b["start"] <= b["end"] == "2025-12-31"
    b = client.get("/api/analytics/balances", params={"start": "2026-03-01"}).json()
    assert b["start"] == "2026-03-01" <= b["end"]


def test_balances_pending_excludes_never_posted_and_respects_the_range(
    client: TestClient,
) -> None:
    # BUG-0006: pending_cents summed every pending row, incl. ones that never posted.
    from tests.helpers import bank_csv, bank_line, commit, preview

    _bank(
        client,
        bank_line("03/05/2026", "MYSTERY HOLD", "-12.00", "MISC_DEBIT"),  # pending
        bank_line("03/04/2026", "COFFEE", "-1.00", balance="100.00"),
    )
    [p] = preview(
        client,
        (
            "Chase0001_Activity_b.csv",
            bank_csv(
                bank_line("03/22/2026", "FRESH HOLD", "-3.00", "MISC_DEBIT"),  # pending, current
                bank_line("03/20/2026", "GROCER", "-5.00", balance="95.00"),
            ),
        ),
    )
    commit(client, (p["token"], None))  # flags MYSTERY HOLD as never posted
    acct = client.get("/api/analytics/balances").json()["accounts"][0]
    assert acct["pending_cents"] == -300
    early = client.get(
        "/api/analytics/balances", params={"start": "2026-03-01", "end": "2026-03-10"}
    ).json()["accounts"][0]
    assert early["pending_cents"] == 0


def test_export_is_one_consistent_snapshot(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # BUG-0009: a commit between two table reads showed up in one CSV but not another.
    import csv
    import io
    import zipfile

    from sqlalchemy import text

    import ledger.api.ops as ops

    app = client.app  # type: ignore[attr-defined]
    real_writestr = zipfile.ZipFile.writestr
    done = {"inserted": False}

    def writestr(self, name, data, *a, **k):  # type: ignore[no-untyped-def]
        if name == "accounts.csv" and not done["inserted"]:
            done["inserted"] = True  # another request commits while the export runs
            with app.state.engine.begin() as c:
                c.execute(
                    text(
                        "INSERT INTO payees (name, created_at, updated_at) VALUES ('Late', "
                        "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                    )
                )
        return real_writestr(self, name, data, *a, **k)

    monkeypatch.setattr(zipfile.ZipFile, "writestr", writestr)
    r = client.get("/api/export")
    z = zipfile.ZipFile(io.BytesIO(r.content))
    payees = list(csv.DictReader(io.StringIO(z.read("payees.csv").decode())))
    assert all(p["name"] != "Late" for p in payees)  # the export saw its own snapshot
    assert ops is not None


def test_a_failed_local_prune_does_not_fail_the_backup(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # BUG-0009: an OSError from pruning (a file open on Windows) turned a successful
    # Backup now into a 500.
    import ledger.ops.backup as backup_mod

    def bad_prune(*a, **k):  # type: ignore[no-untyped-def]
        raise PermissionError("file in use")

    monkeypatch.setattr(backup_mod, "prune", bad_prune)
    r = client.post("/api/backups")
    assert r.status_code == 201, r.text


def test_json_logs_drop_uvicorn_color_message() -> None:
    import json
    import logging

    from ledger.logs import JsonFormatter

    rec = logging.LogRecord("uvicorn.error", logging.INFO, __file__, 1, "Started", (), None)
    rec.color_message = "Started \x1b[36m%d\x1b[0m"
    assert "color_message" not in json.loads(JsonFormatter().format(rec))


def test_billing_day_tie_takes_the_later_day() -> None:
    # BUG-0008: 31, 30, 31, 30 picked 30, so a 31st charge looked a day late.
    from ledger.recurring.detect import Occ
    from ledger.recurring.service import _anchor

    occs = [
        Occ(i, d, -500)
        for i, d in enumerate(
            [date(2026, 3, 31), date(2026, 4, 30), date(2026, 5, 31), date(2026, 6, 30)]
        )
    ]
    assert _anchor(list(reversed(occs))) == 31


def test_a_pending_charge_means_not_late(client: TestClient) -> None:
    # BUG-0008: the newest charge visible as pending still read "late 2 d".
    from tests.helpers import bank_line

    lines = [
        bank_line(f"{m:02d}/07/2026", "STREAMFLIX", "-15.49", balance=f"{900 - m}.00")
        for m in (1, 2, 3, 4)
    ]
    _bank(
        client,
        *lines,
        bank_line("05/07/2026", "STREAMFLIX", "-15.49"),  # this month's, still pending
        bank_line("05/09/2026", "COFFEE", "-1.00", balance="890.00"),  # the horizon
    )
    [s] = client.get("/api/recurring").json()["series"]
    assert (s["late_days"], s["missed"]) == (None, False)


def test_a_never_posted_hold_does_not_hide_a_stopped_subscription(client: TestClient) -> None:
    # Review of BUG-0008: any later pending row cleared late/missed/ended forever.
    from tests.helpers import bank_csv, bank_line, commit, preview

    lines = [
        bank_line(f"{m:02d}/07/2026", "STREAMFLIX", "-15.49", balance=f"{900 - m}.00")
        for m in (1, 2, 3, 4)
    ]
    _bank(client, *lines, bank_line("05/07/2026", "STREAMFLIX", "-15.49"))  # a hold
    [p] = preview(
        client,
        (
            "Chase0001_Activity_b.csv",
            bank_csv(bank_line("08/20/2026", "COFFEE", "-1.00", balance="880.00")),
        ),
    )
    commit(client, (p["token"], None))  # proves the hold never posted
    [s] = client.get("/api/recurring").json()["series"]
    assert s["ended"] or s["missed"]


def test_an_unrelated_pending_charge_does_not_hide_a_missed_month(client: TestClient) -> None:
    from tests.helpers import bank_line

    lines = [
        bank_line(f"{m:02d}/01/2026", "GYMCO", "-40.00", balance=f"{900 - m}.00")
        for m in (1, 2, 3, 4)
    ]
    _bank(
        client,
        *lines,
        bank_line("06/11/2026", "GYMCO", "-38.00"),  # a one-off, far from the 05-01 due date
        bank_line("06/12/2026", "COFFEE", "-1.00", balance="880.00"),
    )
    [s] = client.get("/api/recurring").json()["series"]
    assert s["missed"] and s["late_days"]


def test_long_upload_names_keep_their_account(client: TestClient) -> None:
    # Review of BUG-0011: truncation cut "Chase1234" off, so last4 detection failed.
    from tests.helpers import bank_csv, bank_line, make_account, preview

    make_account(client, "1234")
    name = "My joint checking account export for October 2026 - Chase1234_Activity_20261009.CSV"
    [p] = preview(client, (name, bank_csv(bank_line("01/05/2026", "A", "-1.00", balance="9.00"))))
    assert (p["last4"], p["filename"]) == ("1234", name)
    assert p["account_id"] is not None


def test_grid_totals_report_pending_sum_and_transfer_rows(client: TestClient) -> None:
    # BUG-0004 / BUG-0005: the footer showed a pending count but not its sum, and a
    # receiving account's outflow-only transfer volume read 0.00 with no count.
    from tests.helpers import bank_csv, bank_line, commit, make_account, preview

    _bank(
        client,
        bank_line("03/05/2026", "HOLD", "-7.00", "MISC_DEBIT"),  # pending
        bank_line("03/04/2026", "COFFEE", "-1.00", balance="100.00"),
    )
    make_account(client, "0002", kind="savings")
    for name, line in (
        (
            "Chase0001_Activity_b.csv",
            bank_line(
                "03/06/2026",
                "Online Transfer to SAV ...0002 transaction#: 9 03/06",
                "-50.00",
                "ACCT_XFER",
                "50.00",
            ),
        ),
        (
            "Chase0002_Activity_a.csv",
            bank_line(
                "03/06/2026",
                "Online Transfer from CHK ...0001 transaction#: 9",
                "50.00",
                "ACCT_XFER",
                "50.00",
            ),
        ),
    ):
        [p] = preview(client, (name, bank_csv(line)))
        commit(client, (p["token"], None))
    t = client.get("/api/transactions").json()["totals"]
    assert (t["pending_count"], t["pending_cents"]) == (1, -700)
    assert (t["transfers_count"], t["transfers_cents"]) == (2, 5000)
    sav = next(a["id"] for a in client.get("/api/accounts").json() if a["last4"] == "0002")
    t = client.get("/api/transactions", params={"account_id": sav}).json()["totals"]
    assert (t["transfers_count"], t["transfers_cents"]) == (1, 0)  # the receiving side


def test_budget_for_an_unknown_category_is_404(client: TestClient) -> None:
    r = client.put("/api/budgets/2026-01/99999", json={"amount_cents": 100})
    assert r.status_code == 404
