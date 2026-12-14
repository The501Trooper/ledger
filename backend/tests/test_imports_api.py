from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from ledger.config import Settings
from ledger.models import Transaction, TransactionLoanParts
from tests.helpers import FIX, bank_csv, bank_line, commit, make_account, preview

BANK = "Chase0001_Activity_20260305.csv"
CARD = "Chase0009_Activity_20260305.csv"


def fixture(name: str) -> tuple[str, bytes]:
    return name, (FIX / name).read_bytes()


def test_preview_without_account_then_commit(client: TestClient, session: Session) -> None:
    [p] = preview(client, fixture(BANK))
    assert p["last4"] == "0001" and p["account_id"] is None
    assert p["parser"] == "chase_bank" and p["suggested_kind"] == "checking"
    assert (p["rows_total"], p["rows_new"], p["rows_duplicate"]) == (6, 6, 0)
    assert p["error"] is None
    [r] = commit(client, (p["token"], None))
    assert r["ok"] is False and "account" in r["error"].lower()

    acct = make_account(client, "0001")
    [p] = preview(client, fixture(BANK))
    assert p["account_id"] == acct
    [r] = commit(client, (p["token"], None))
    assert r["ok"] is True
    imp = r["import"]
    assert (imp["rows_new"], imp["rows_duplicate"]) == (6, 0)
    assert imp["warnings"] == []
    txns = session.scalars(select(Transaction).order_by(Transaction.row_index)).all()
    assert len(txns) == 6
    assert txns[0].status == "pending" and txns[0].normalized_key == "CSP*TEST ARCADE SPRINGFIELD"
    assert txns[1].dedupe_key == txns[2].dedupe_key  # twins


def test_reupload_same_file_is_already_imported(client: TestClient) -> None:
    make_account(client, "0001")
    [p] = preview(client, fixture(BANK))
    commit(client, (p["token"], None))
    [p2] = preview(client, fixture(BANK))
    assert p2["already_imported"] is True
    [r] = commit(client, (p2["token"], None))
    assert r["ok"] is False and "already imported" in r["error"]


def test_same_file_twice_in_batch(client: TestClient, session: Session) -> None:
    make_account(client, "0001")
    a, b = preview(client, fixture(BANK), fixture(BANK))
    r1, r2 = commit(client, (a["token"], None), (b["token"], None))
    assert r1["ok"] is True
    assert r2["ok"] is False and "already imported" in r2["error"]
    assert len(session.scalars(select(Transaction)).all()) == 6


def test_overlapping_files_same_batch(client: TestClient, session: Session) -> None:
    make_account(client, "0002")
    older = bank_csv(
        bank_line("03/02/2026", "B SHOP", "-2.00", balance="98.00"),
        bank_line("03/01/2026", "A SHOP", "-1.00", balance="100.00"),
    )
    newer = bank_csv(
        bank_line("03/03/2026", "C SHOP", "-3.00", balance="95.00"),
        bank_line("03/02/2026", "B SHOP", "-2.00", balance="98.00"),
    )
    a, b = preview(
        client,
        ("Chase0002_Activity_20260302.csv", older),
        ("Chase0002_Activity_20260303.csv", newer),
    )
    r1, r2 = commit(client, (a["token"], None), (b["token"], None))
    assert r1["import"]["rows_new"] == 2
    assert (r2["import"]["rows_new"], r2["import"]["rows_duplicate"]) == (1, 1)
    assert len(session.scalars(select(Transaction)).all()) == 3


def test_pending_then_posted_across_imports(client: TestClient, session: Session) -> None:
    make_account(client, "0003")
    first = bank_csv(
        bank_line(
            "03/05/2026", "POS DEBIT  CSP*TEST ARCADE SPRINGFIELD IL", "-20.00", "MISC_DEBIT"
        ),
        bank_line("03/04/2026", "X", "-1.00", balance="100.00"),
    )
    second = bank_csv(
        bank_line(
            "03/06/2026",
            "CSP*TEST ARCADE SPRINGFIELD IL 03/05",
            "-20.00",
            "DEBIT_CARD",
            balance="80.00",
        ),
        bank_line("03/04/2026", "X", "-1.00", balance="100.00"),
    )
    [p] = preview(client, ("Chase0003_Activity_a.csv", first))
    commit(client, (p["token"], None))
    pending = session.scalars(select(Transaction).where(Transaction.status == "pending")).one()
    pending_id = pending.id
    [p] = preview(client, ("Chase0003_Activity_b.csv", second))
    assert p["rows_pending_updated"] == 1 and p["rows_new"] == 0
    [r] = commit(client, (p["token"], None))
    assert r["import"]["rows_pending_updated"] == 1
    session.expire_all()
    t = session.get(Transaction, pending_id)
    assert t is not None and t.status == "posted" and t.balance_cents == 8000
    assert t.raw_description == "CSP*TEST ARCADE SPRINGFIELD IL 03/05"
    assert len(session.scalars(select(Transaction)).all()) == 2


def test_renamed_file_requires_account(client: TestClient) -> None:
    acct = make_account(client, "0001")
    [p] = preview(client, ("october.csv", (FIX / BANK).read_bytes()))
    assert p["last4"] is None and p["account_id"] is None
    [r] = commit(client, (p["token"], None))
    assert r["ok"] is False
    res = client.post("/api/imports/repreview", json={"token": p["token"], "account_id": acct})
    assert res.json()["account_id"] == acct
    [r] = commit(client, (p["token"], acct))
    assert r["ok"] is True and r["import"]["rows_new"] == 6


def test_header_only_and_binary_files(client: TestClient) -> None:
    make_account(client, "0004")
    header_only = bank_csv()
    binary = b"%PDF-1.7\x00\x01\x02binary"
    a, b = preview(client, ("Chase0004_Activity_x.csv", header_only), ("statement.pdf", binary))
    assert a["error"] is None and a["rows_total"] == 0
    assert b["error"] is not None and "Unrecognized file format" in b["error"]
    [r] = commit(client, (a["token"], None))
    assert r["ok"] is True and "no transactions" in r["import"]["warnings"][0].lower()
    [r] = commit(client, (b["token"], None))
    assert r["ok"] is False


def test_parse_error_is_reported_in_preview(client: TestClient) -> None:
    bad = bank_csv(bank_line("03/05/2026", "X", "abc", balance="1.00"))
    [p] = preview(client, ("Chase0005_Activity_x.csv", bad))
    assert p["error"] is not None and "line 2" in p["error"]


def test_balance_gap_warning(client: TestClient) -> None:
    make_account(client, "0006")
    gappy = bank_csv(
        bank_line("03/03/2026", "C", "-3.00", balance="50.00"),
        bank_line("03/01/2026", "A", "-1.00", balance="100.00"),
    )
    [p] = preview(client, ("Chase0006_Activity_x.csv", gappy))
    [r] = commit(client, (p["token"], None))
    assert any("Balance gap on 2026-03-03" in w for w in r["import"]["warnings"])


def test_card_import_and_external_account_rejected(client: TestClient) -> None:
    make_account(client, "0009", kind="credit")
    ext = make_account(client, "0010", kind="external")
    [p] = preview(client, fixture(CARD))
    assert p["suggested_kind"] == "credit"
    [r] = commit(client, (p["token"], None))
    assert r["import"]["rows_new"] == 4
    [p] = preview(client, ("other.csv", (FIX / CARD).read_bytes() + b"\r\n"))
    [r] = commit(client, (p["token"], ext))
    assert r["ok"] is False and "external" in r["error"]


def test_history_download_and_delete(
    client: TestClient, session: Session, settings: Settings
) -> None:
    make_account(client, "0001")
    [p] = preview(client, fixture(BANK))
    [r] = commit(client, (p["token"], None))
    imp_id = r["import"]["id"]
    history = client.get("/api/imports").json()
    assert [h["id"] for h in history] == [imp_id]
    assert history[0]["account_last4"] == "0001"
    assert client.get(f"/api/imports/{imp_id}/file").content == (FIX / BANK).read_bytes()
    assert client.delete(f"/api/imports/{imp_id}").status_code == 204
    assert session.scalars(select(Transaction)).all() == []
    assert client.get("/api/imports").json() == []
    assert any(settings.backups_dir.glob("ledger-*-pre-delete-import-*.db"))
    [p] = preview(client, fixture(BANK))
    assert p["already_imported"] is False  # can be re-imported after delete


def test_bad_token_rejected(client: TestClient) -> None:
    [r] = commit(client, ("../../etc", None))
    assert r["ok"] is False
    res = client.post("/api/imports/repreview", json={"token": "nope", "account_id": None})
    assert res.status_code == 404


def _coffee_files() -> tuple[bytes, bytes]:
    a = bank_csv(
        bank_line("03/05/2026", "COFFEE SHOP SPRINGFIELD IL", "-5.25", "DEBIT_CARD"),
        bank_line("03/03/2026", "A", "-1.00", balance="100.00"),
    )
    b = bank_csv(
        bank_line("03/09/2026", "B", "-1.00", balance="93.75"),
        bank_line("03/07/2026", "COFFEE SHOP SPRINGFIELD IL 03/05", "-5.25", balance="94.75"),
    )
    return a, b


def test_pending_posts_in_next_file_starting_after_it(client: TestClient, session: Session) -> None:
    # Review I1: next export starts the day after the previous one ended.
    make_account(client, "0007")
    a, b = _coffee_files()
    [p] = preview(client, ("Chase0007_Activity_a.csv", a))
    commit(client, (p["token"], None))
    [p] = preview(client, ("Chase0007_Activity_b.csv", b))
    assert p["rows_pending_updated"] == 1 and p["rows_new"] == 1
    commit(client, (p["token"], None))
    rows = session.scalars(select(Transaction)).all()
    assert len(rows) == 3 and all(t.status == "posted" for t in rows)


def test_older_file_committed_after_newer(client: TestClient, session: Session) -> None:
    # Review I2: commit order newest first must not re-insert the stale pending row.
    make_account(client, "0008")
    a, b = _coffee_files()
    pb, pa = preview(client, ("Chase0008_Activity_b.csv", b), ("Chase0008_Activity_a.csv", a))
    commit(client, (pb["token"], None), (pa["token"], None))
    rows = session.scalars(select(Transaction)).all()
    assert sorted(t.raw_description for t in rows) == ["A", "B", "COFFEE SHOP SPRINGFIELD IL 03/05"]
    assert all(t.status == "posted" for t in rows)


def test_delete_refused_while_newer_overlapping_import_exists(
    client: TestClient, session: Session
) -> None:
    # Review I3: deleting A would drop rows that B only counted as duplicates.
    make_account(client, "0011")
    a = bank_csv(
        bank_line("03/04/2026", "X", "-1.00", balance="99.00"),
        bank_line("03/03/2026", "W", "-1.00", balance="100.00"),
    )
    b = bank_csv(
        bank_line("03/06/2026", "Y", "-1.00", balance="98.00"),
        bank_line("03/04/2026", "X", "-1.00", balance="99.00"),
    )
    later = bank_csv(bank_line("04/10/2026", "Z", "-1.00", balance="97.00"))
    [pa] = preview(client, ("Chase0011_Activity_a.csv", a))
    [ra] = commit(client, (pa["token"], None))
    [pb] = preview(client, ("Chase0011_Activity_b.csv", b))
    [rb] = commit(client, (pb["token"], None))
    [pl] = preview(client, ("Chase0011_Activity_later.csv", later))
    [rl] = commit(client, (pl["token"], None))
    res = client.delete(f"/api/imports/{ra['import']['id']}")
    assert res.status_code == 409
    assert "Chase0011_Activity_b.csv" in res.json()["detail"]
    assert len(session.scalars(select(Transaction)).all()) == 4
    # A non-overlapping newer import does not block; deleting newest-first works.
    assert client.delete(f"/api/imports/{rl['import']['id']}").status_code == 204
    assert client.delete(f"/api/imports/{rb['import']['id']}").status_code == 204
    assert client.delete(f"/api/imports/{ra['import']['id']}").status_code == 204
    session.expire_all()
    assert session.scalars(select(Transaction)).all() == []


LOAN_HTM = "Loan_History_Synthetic.htm"


def make_liability(client: TestClient) -> int:
    res = client.post(
        "/api/accounts", json={"last4": None, "name": "Car loan", "kind": "liability"}
    )
    assert res.status_code == 201, res.text
    return int(res.json()["id"])


def test_import_html_loan_into_liability(client: TestClient, session: Session) -> None:
    acct = make_liability(client)
    [p] = preview(client, (LOAN_HTM, (FIX / LOAN_HTM).read_bytes()))
    assert p["account_id"] is None and p["error"] is None
    assert p["parser"] == "html_loan" and p["suggested_kind"] == "liability"
    [r] = commit(client, (p["token"], acct))
    assert r["ok"] is True, r
    assert r["import"]["warnings"] == [] and r["import"]["account_last4"] is None
    parts = session.scalars(select(TransactionLoanParts)).all()
    assert len(parts) == 6  # every row but "New loan"
    txns = {t.id: t for t in session.scalars(select(Transaction))}
    for part in parts:
        assert part.principal_cents + part.interest_cents == txns[part.transaction_id].amount_cents
    got = client.get(f"/api/imports/{r['import']['id']}/file")
    assert got.content == (FIX / LOAN_HTM).read_bytes() and "html" in got.headers["content-type"]


def test_reimport_overlapping_print_adds_only_new_rows_and_parts(
    client: TestClient, session: Session
) -> None:
    acct = make_liability(client)
    html = (FIX / LOAN_HTM).read_text(encoding="utf-8")
    [p] = preview(client, (LOAN_HTM, html.encode()))
    commit(client, (p["token"], acct))
    row = """<tr class="rows">
<td class="trancdate">
{d}   </td>
<td class="specdesp">Online banking Payment GROSS AMT: $-300.00 PRINCIPAL: $-{p}
 INTEREST: ${i} - Example CU Online Transfer</td>
<td class="deb nowrap"></td>
<td class="cred nowrap">-$300.00</td>
<td class="bal nowrap">${b}</td>
</tr>
"""
    extra = row.format(d="09/15/25", p="265.00", i="35.00", b="13,183.95") + row.format(
        d="10/15/25", p="267.00", i="33.00", b="12,916.95"
    )
    longer = html.replace("</tbody>", extra + "</tbody>")
    [p2] = preview(client, ("Loan_more.htm", longer.encode()))
    res = client.post("/api/imports/repreview", json={"token": p2["token"], "account_id": acct})
    p2 = res.json()
    assert (p2["rows_total"], p2["rows_new"], p2["rows_duplicate"]) == (9, 2, 7)
    [r] = commit(client, (p2["token"], acct))
    assert r["ok"] is True and r["import"]["rows_new"] == 2
    assert len(session.scalars(select(TransactionLoanParts)).all()) == 8


def test_html_loan_into_checking_has_notice(client: TestClient) -> None:
    acct = make_account(client, "0001")
    [p] = preview(client, (LOAN_HTM, (FIX / LOAN_HTM).read_bytes()))
    res = client.post("/api/imports/repreview", json={"token": p["token"], "account_id": acct})
    assert res.status_code == 200, res.text
    notices = res.json()["notices"]
    assert any("This is a loan export, but" in n and "checking account" in n for n in notices)
