"""Transfer service + import integration (M2)."""

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from ledger.models import Transaction, Transfer, TransferExternalRejection
from ledger.transfers import service
from tests.helpers import FIX, add_rows, bank_csv, bank_line, commit, make_account, preview


def _import(client: TestClient, name: str, *lines: str) -> dict:  # type: ignore[type-arg]
    [p] = preview(client, (name, bank_csv(*lines)))
    [r] = commit(client, (p["token"], None))
    assert r["ok"], r
    return r["import"]  # type: ignore[no-any-return]


def _out(day: str, ref: str, amount: str = "-50.00", bal: str | None = "950.00") -> str:
    return bank_line(
        day,
        f"Online Transfer to SAV ...0002 transaction#: {ref} {day[:5]}",
        amount,
        "ACCT_XFER",
        balance=bal,
    )


def _in(day: str, ref: str, amount: str = "50.00", bal: str | None = "1050.00") -> str:
    return bank_line(
        day,
        f"Online Transfer from CHK ...0001 transaction#: {ref}",
        amount,
        "ACCT_XFER",
        balance=bal,
    )


@pytest.fixture
def two_accounts(client: TestClient) -> tuple[int, int]:
    return make_account(client, "0001"), make_account(client, "0002", kind="savings")


def _transfers(session: Session) -> list[Transfer]:
    session.expire_all()
    return list(session.scalars(select(Transfer)))


def test_pair_links_when_second_side_is_imported(
    client: TestClient, session: Session, two_accounts: tuple[int, int]
) -> None:
    first = _import(client, "Chase0001_Activity_a.csv", _out("03/02/2026", "111"))
    assert first["transfers_matched"] == 0
    second = _import(client, "Chase0002_Activity_a.csv", _in("03/02/2026", "111"))
    assert second["transfers_matched"] == 1
    [tr] = _transfers(session)
    src = session.get(Transaction, tr.from_txn_id)
    assert tr.method == "txn_id" and tr.bank_ref == "111"
    assert src is not None and src.amount_cents == -5000


def test_deleting_one_side_unpairs_the_other(
    client: TestClient, session: Session, two_accounts: tuple[int, int]
) -> None:
    _import(client, "Chase0001_Activity_a.csv", _out("03/02/2026", "111"))
    second = _import(client, "Chase0002_Activity_a.csv", _in("03/02/2026", "111"))
    assert client.delete(f"/api/imports/{second['id']}").status_code == 204
    assert _transfers(session) == []
    [row] = service.unpaired(session)
    assert row.amount_cents == -5000


def test_unlinked_pair_is_not_relinked(
    client: TestClient, session: Session, two_accounts: tuple[int, int]
) -> None:
    _import(client, "Chase0001_Activity_a.csv", _out("03/02/2026", "111"))
    _import(client, "Chase0002_Activity_a.csv", _in("03/02/2026", "111"))
    [tr] = _transfers(session)
    service.unlink(session, tr.id)
    session.commit()
    assert service.rematch(session) == 0
    session.commit()
    assert _transfers(session) == []
    _import(client, "Chase0001_Activity_b.csv", _out("03/09/2026", "222", bal="900.00"))
    assert _transfers(session) == []  # later imports don't relink it either
    assert len(service.unpaired(session)) == 3


def test_pending_side_links_once_posted(
    client: TestClient, session: Session, two_accounts: tuple[int, int]
) -> None:
    _import(client, "Chase0002_Activity_a.csv", _in("03/02/2026", "111"))
    _import(client, "Chase0001_Activity_a.csv", _out("03/02/2026", "111", bal=None))
    assert _transfers(session) == []  # pending side is not matched
    third = _import(client, "Chase0001_Activity_b.csv", _out("03/02/2026", "111"))
    assert third["rows_pending_updated"] == 1 and third["transfers_matched"] == 1
    assert len(_transfers(session)) == 1


def test_manual_link_validation(
    client: TestClient, session: Session, two_accounts: tuple[int, int]
) -> None:
    _import(
        client,
        "Chase0001_Activity_a.csv",
        bank_line("03/02/2026", "CASH MOVE", "-50.00", "MISC_DEBIT", balance="950.00"),
        bank_line("03/01/2026", "OTHER", "-50.00", "MISC_DEBIT", balance="1000.00"),
    )
    _import(
        client,
        "Chase0002_Activity_a.csv",
        bank_line("03/04/2026", "CASH IN 2", "49.00", "MISC_CREDIT", balance="99.00"),
        bank_line("03/03/2026", "CASH IN", "50.00", "MISC_CREDIT", balance="50.00"),
    )
    rows = {t.raw_description: t for t in session.scalars(select(Transaction))}
    out_, other, in_ = rows["CASH MOVE"], rows["OTHER"], rows["CASH IN"]
    with pytest.raises(service.TransferError, match="different accounts"):
        service.link(session, out_.id, other.id, None)
    with pytest.raises(service.TransferError, match="opposite"):
        service.link(session, out_.id, rows["CASH IN 2"].id, None)
    tr = service.link(session, in_.id, out_.id, None)
    session.commit()
    assert (tr.from_txn_id, tr.to_txn_id, tr.method) == (out_.id, in_.id, "manual")
    with pytest.raises(service.TransferError, match="already"):
        service.link(session, other.id, in_.id, None)
    session.refresh(out_)
    assert out_.transfer_manual is True


def test_manual_external_link(client: TestClient, session: Session) -> None:
    make_account(client, "0001")
    ext = make_account(client, "8106", kind="external")
    chk = make_account(client, "0003")
    _import(
        client,
        "Chase0001_Activity_a.csv",
        bank_line("03/02/2026", "EXAMPLE CU TRANSFER", "-75.00", "ACH_DEBIT", balance="925.00"),
    )
    [row] = session.scalars(select(Transaction)).all()
    with pytest.raises(service.TransferError, match="external"):
        service.link(session, row.id, None, chk)
    tr = service.link(session, row.id, None, ext)
    assert (tr.from_txn_id, tr.to_txn_id, tr.external_account_id) == (row.id, None, ext)


def test_not_transfer_hides_row_from_unpaired(
    client: TestClient, session: Session, two_accounts: tuple[int, int]
) -> None:
    _import(client, "Chase0001_Activity_a.csv", _out("03/02/2026", "111"))
    [row] = service.unpaired(session)
    service.set_not_transfer(session, row.id, True)
    session.commit()
    assert service.unpaired(session) == []
    _import(client, "Chase0002_Activity_a.csv", _in("03/02/2026", "111"))
    assert _transfers(session) == []  # never auto-matched once dismissed
    service.set_not_transfer(session, row.id, False)
    assert service.rematch(session) == 1


def test_suggestions_rank_by_days_with_reason(
    client: TestClient, session: Session, two_accounts: tuple[int, int]
) -> None:
    _import(client, "Chase0001_Activity_a.csv", _out("03/02/2026", "111"))
    _import(
        client,
        "Chase0002_Activity_a.csv",
        bank_line("03/05/2026", "DEPOSIT", "50.00", "MISC_CREDIT", balance="150.00"),
        bank_line("03/03/2026", "DEPOSIT", "50.00", "MISC_CREDIT", balance="100.00"),
        bank_line("03/02/2026", "WRONG AMOUNT", "49.00", "MISC_CREDIT", balance="50.00"),
    )
    [row] = service.unpaired(session)
    sugg = service.suggestions(session, row)
    assert [(s.txn.posted_date.day, s.days) for s in sugg] == [(3, 1), (5, 3)]
    assert sugg[0].reason == "same amount, 1 day, CHK ··0001 → SAV ··0002"


def test_card_autopay_ach_is_linked_on_import(client: TestClient, session: Session) -> None:
    make_account(client, "0001")
    make_account(client, "0009", kind="credit")
    _import(
        client,
        "Chase0001_Activity_a.csv",
        bank_line(
            "03/15/2026",
            "CHASE CREDIT CRD AUTOPAY                    PPD ID: 123",
            "-200.00",
            "ACH_DEBIT",
            balance="800.00",
        ),
    )
    [p] = preview(
        client,
        (
            "Chase0009_Activity_a.csv",
            b"Transaction Date,Post Date,Description,Category,Type,Amount,Memo\r\n"
            b"03/16/2026,03/16/2026,AUTOMATIC PAYMENT - THANK,,Payment,200.00,\r\n",
        ),
    )
    [r] = commit(client, (p["token"], None))
    assert r["import"]["transfers_matched"] == 1
    [tr] = _transfers(session)
    assert tr.method == "amount_date"


def test_external_account_becoming_tracked_relinks(client: TestClient, session: Session) -> None:
    # Review #2: one-sided external links must give way once the account is tracked.
    make_account(client, "0001")
    ext = make_account(client, "0002", kind="external")
    _import(client, "Chase0001_Activity_a.csv", _out("03/02/2026", "7"))
    assert [t.method for t in _transfers(session)] == ["external"]
    assert client.patch(f"/api/accounts/{ext}", json={"kind": "savings"}).status_code == 200
    second = _import(client, "Chase0002_Activity_a.csv", _in("03/02/2026", "7"))
    assert second["transfers_matched"] == 1
    [tr] = _transfers(session)
    assert tr.method == "txn_id" and tr.to_txn_id is not None and tr.external_account_id is None


def test_manual_link_rejects_pending_and_clears_counterpart_dismissal(
    client: TestClient, session: Session, two_accounts: tuple[int, int]
) -> None:
    # Review #3/#4.
    _import(
        client,
        "Chase0001_Activity_a.csv",
        bank_line("03/04/2026", "CASH MOVE", "-30.00", "MISC_DEBIT", balance="900.00"),
        bank_line("03/03/2026", "PENDING MOVE", "-40.00", "MISC_DEBIT"),
    )
    _import(
        client,
        "Chase0002_Activity_a.csv",
        bank_line("03/04/2026", "CASH IN 40", "40.00", "MISC_CREDIT", balance="70.00"),
        bank_line("03/04/2026", "CASH IN", "30.00", "MISC_CREDIT", balance="30.00"),
    )
    rows = {t.raw_description: t for t in session.scalars(select(Transaction))}
    with pytest.raises(service.TransferError, match="pending"):
        service.link(session, rows["CASH IN 40"].id, rows["PENDING MOVE"].id, None)
    service.set_not_transfer(session, rows["CASH IN"].id, True)
    service.link(session, rows["CASH MOVE"].id, rows["CASH IN"].id, None)
    session.commit()
    session.refresh(rows["CASH IN"])
    assert rows["CASH IN"].not_transfer is False


def test_dismissed_rows_listed_and_restorable(
    client: TestClient, session: Session, two_accounts: tuple[int, int]
) -> None:
    # Review #1: "Not a transfer" must be visible and reversible.
    _import(client, "Chase0001_Activity_a.csv", _out("03/02/2026", "111"))
    [row] = service.unpaired(session)
    assert (
        client.put(f"/api/transactions/{row.id}/not-transfer", json={"value": True}).status_code
        == 200
    )
    dismissed = client.get("/api/transfers/dismissed").json()
    assert [d["id"] for d in dismissed] == [row.id]
    client.put(f"/api/transactions/{row.id}/not-transfer", json={"value": False})
    assert client.get("/api/transfers/dismissed").json() == []
    assert client.get("/api/transfers/summary").json()["unpaired"] == 1


def test_deleting_an_import_never_relinks_a_rejected_pair(
    client: TestClient, session: Session, two_accounts: tuple[int, int]
) -> None:
    # BUG-0003: unlink X<->W, hand-link both elsewhere, delete that import: both lost
    # their manual flag and X<->W auto-linked again on their shared transaction#.
    _import(client, "Chase0001_Activity_a.csv", _out("03/02/2026", "111"))
    _import(client, "Chase0002_Activity_a.csv", _in("03/02/2026", "111"))
    [tr] = _transfers(session)
    x, w = tr.from_txn_id, tr.to_txn_id
    service.unlink(session, tr.id)
    session.commit()
    make_account(client, "0003")
    other = _import(
        client,
        "Chase0003_Activity_a.csv",
        bank_line("03/03/2026", "CASH IN", "50.00", "MISC_CREDIT", balance="150.00"),
        bank_line("03/02/2026", "CASH OUT", "-50.00", "MISC_DEBIT", balance="100.00"),
    )
    y, z = (
        session.scalar(
            select(Transaction.id).where(
                Transaction.amount_cents == amt, Transaction.import_id == other["id"]
            )
        )
        for amt in (5000, -5000)
    )
    assert x is not None and w is not None and y is not None and z is not None
    service.link(session, x, y, None)
    service.link(session, w, z, None)
    session.commit()
    assert client.delete(f"/api/imports/{other['id']}").status_code == 204
    assert _transfers(session) == []  # X and W stay apart


def test_suggestions_put_an_unlinked_pair_last_and_say_so(
    client: TestClient, session: Session, two_accounts: tuple[int, int]
) -> None:
    # BUG-0015: the pair just unlinked was usually the top suggestion; one click relinked it.
    _import(client, "Chase0001_Activity_a.csv", _out("03/02/2026", "111"))
    _import(
        client,
        "Chase0002_Activity_a.csv",
        _in("03/04/2026", "999", bal="1100.00"),  # 2 days away, never rejected
        _in("03/02/2026", "111"),
    )
    [tr] = _transfers(session)
    x, w = tr.from_txn_id, tr.to_txn_id
    service.unlink(session, tr.id)
    session.commit()
    src = session.get(Transaction, x)
    assert src is not None
    got = service.suggestions(session, src)
    assert [s.txn.id for s in got][-1] == w
    assert "unlinked" in got[-1].reason and "unlinked" not in got[0].reason
    assert (got[0].unlinked, got[-1].unlinked) == (False, True)


def test_deleting_an_import_never_relinks_a_rejected_external_link(
    client: TestClient, session: Session, two_accounts: tuple[int, int]
) -> None:
    # BUG-0015: unlink X -> external E, hand-link X <-> Y, delete Y's import: X's manual
    # flag was cleared and the matcher linked X to E again.
    make_account(client, "8106", kind="external")
    _import(
        client,
        "Chase0001_Activity_a.csv",
        bank_line(
            "03/02/2026",
            "Online Transfer to CHK ...8106 transaction#: 5 03/02",
            "-50.00",
            "ACCT_XFER",
            "950.00",
        ),
    )
    [tr] = _transfers(session)
    x = tr.from_txn_id
    assert tr.external_account_id is not None and x is not None
    service.unlink(session, tr.id)
    session.commit()
    other = _import(
        client,
        "Chase0002_Activity_a.csv",
        bank_line("03/02/2026", "CASH IN", "50.00", "MISC_CREDIT", "1050.00"),
    )
    y = session.scalar(select(Transaction.id).where(Transaction.import_id == other["id"]))
    assert y is not None
    service.link(session, x, y, None)
    session.commit()
    assert client.delete(f"/api/imports/{other['id']}").status_code == 204
    assert _transfers(session) == []  # X stays unlinked from the external account


# --- loan payments (FEAT-0018) ----------------------------------------------------------

LOAN_HTM = "Loan_History_Synthetic.htm"
KEY = "example cu transfer"


def _liability(client: TestClient, key: str | None = KEY, name: str = "Car loan") -> int:
    res = client.post("/api/accounts", json={"name": name, "kind": "liability"})
    assert res.status_code == 201, res.text
    acct = int(res.json()["id"])
    if key is not None:
        res = client.patch(f"/api/accounts/{acct}", json={"payment_match_key": key})
        assert res.status_code == 200, res.text
    return acct


def _pay(day: str, amount: str = "-300.00", bal: str = "900.00") -> str:
    return bank_line(day, f"EXAMPLE CU TRANSFER {day[:5]}", amount, "ACH_DEBIT", bal)


def _import_loan(client: TestClient, acct: int) -> dict:  # type: ignore[type-arg]
    [p] = preview(client, (LOAN_HTM, (FIX / LOAN_HTM).read_bytes()))
    [r] = commit(client, (p["token"], acct))
    assert r["ok"], r
    return r["import"]  # type: ignore[no-any-return]


def _by_desc(session: Session) -> dict[str, Transaction]:
    session.expire_all()
    return {t.raw_description: t for t in session.scalars(select(Transaction))}


def _txn(session: Session, txn_id: int | None) -> Transaction:
    t = session.get(Transaction, txn_id) if txn_id is not None else None
    assert t is not None
    return t


def test_loan_payment_type_is_not_a_transfer_candidate(
    client: TestClient, session: Session
) -> None:
    # Chase cards use "Payment"; the loan importer's "PAYMENT" must not be swept in by the
    # transfer-type test (which is case-sensitive).
    chk = make_account(client, "0001")
    [tid] = add_rows(session, chk, [(date(2026, 3, 2), "LOAN THING", 5000)])
    row = _txn(session, tid)
    row.bank_type = "PAYMENT"
    session.commit()
    assert tid not in {t.id for t in service._candidates(session)}
    assert service.unpaired(session) == []


def test_rematch_links_ach_debit_by_key(client: TestClient, session: Session) -> None:
    make_account(client, "0001")
    loan = _liability(client)
    imp = _import(client, "Chase0001_Activity_a.csv", _pay("03/05/2026"))
    assert imp["transfers_matched"] == 1
    [tr] = _transfers(session)
    row = _by_desc(session)["EXAMPLE CU TRANSFER 03/05"]
    assert row.bank_type == "ACH_DEBIT"
    assert (tr.from_txn_id, tr.to_txn_id, tr.external_account_id, tr.method) == (
        row.id,
        None,
        loan,
        "loan",
    )


def test_import_loan_upgrades_existing_links(client: TestClient, session: Session) -> None:
    make_account(client, "0001")
    loan = _liability(client)
    _import(
        client,
        "Chase0001_Activity_a.csv",
        _pay("08/14/2025", bal="500.00"),
        bank_line("07/16/2025", "WARRANTY REFUND TO LOAN", "-125.00", "MISC_DEBIT", "800.00"),
        _pay("06/17/2025", bal="925.00"),
    )
    rows = _by_desc(session)
    hand = service.link(session, rows["WARRANTY REFUND TO LOAN"].id, None, loan)
    session.commit()
    assert sorted(t.method for t in _transfers(session)) == ["loan", "loan", "manual"]
    imp = _import_loan(client, loan)
    assert imp["transfers_matched"] == 3  # three upgrades, nothing new
    got = {
        _txn(session, tr.from_txn_id).raw_description: (
            _txn(session, tr.to_txn_id),
            tr.external_account_id,
            tr.method,
            tr.id,
        )
        for tr in _transfers(session)
    }
    assert set(got) == {
        "EXAMPLE CU TRANSFER 08/14",
        "EXAMPLE CU TRANSFER 06/17",
        "WARRANTY REFUND TO LOAN",
    }
    for desc, (to, ext, method, _) in got.items():
        assert to.account_id == loan and ext is None, desc
        assert method == ("manual" if desc == "WARRANTY REFUND TO LOAN" else "loan")
    assert got["EXAMPLE CU TRANSFER 08/14"][0].posted_date == date(2025, 8, 15)
    assert got["EXAMPLE CU TRANSFER 06/17"][0].posted_date == date(2025, 6, 16)
    assert got["WARRANTY REFUND TO LOAN"][0].amount_cents == 12500
    assert got["WARRANTY REFUND TO LOAN"][3] == hand.id  # upgraded in place


def test_ambiguous_key_stays_unpaired_and_listed(client: TestClient, session: Session) -> None:
    make_account(client, "0001")
    _liability(client)
    _liability(client, "example cu", name="Boat loan")
    _import(client, "Chase0001_Activity_a.csv", _pay("03/05/2026"))
    assert _transfers(session) == []
    assert [t.raw_description for t in service.unpaired(session)] == ["EXAMPLE CU TRANSFER 03/05"]


def test_delete_loan_import_falls_back_to_one_sided(client: TestClient, session: Session) -> None:
    make_account(client, "0001")
    loan = _liability(client)
    _import(client, "Chase0001_Activity_a.csv", _pay("08/14/2025"))
    imp = _import_loan(client, loan)
    [tr] = _transfers(session)
    assert tr.to_txn_id is not None and tr.external_account_id is None
    assert client.delete(f"/api/imports/{imp['id']}").status_code == 204
    [tr] = _transfers(session)
    assert (tr.to_txn_id, tr.external_account_id, tr.method) == (None, loan, "loan")


def test_unlink_loan_link_not_relinked(client: TestClient, session: Session) -> None:
    make_account(client, "0001")
    loan = _liability(client)
    _import(client, "Chase0001_Activity_a.csv", _pay("08/14/2025"), _pay("06/17/2025"))
    one_sided = _transfers(session)[0]
    gone = one_sided.from_txn_id
    service.unlink(session, one_sided.id)
    session.commit()
    assert service.rematch(session) == 0
    session.commit()
    assert session.get(TransferExternalRejection, (gone, loan)) is not None
    _import_loan(client, loan)  # the other payment upgrades; the unlinked one stays alone
    [pair] = _transfers(session)
    assert pair.to_txn_id is not None and pair.from_txn_id != gone
    service.unlink(session, pair.id)
    session.commit()
    assert service.rematch(session) == 0
    assert _transfers(session) == []


def test_manual_link_rejects_a_loan_row_linked_to_a_loan(
    client: TestClient, session: Session
) -> None:
    loan = _liability(client, key=None)
    other = _liability(client, key=None, name="Boat loan")
    [row] = add_rows(session, loan, [(date(2026, 3, 5), "Payment", 30000)])
    for target in (loan, other):
        with pytest.raises(service.TransferError, match="loan"):
            service.link(session, row, None, target)
    assert _transfers(session) == []
