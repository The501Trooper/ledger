"""Import robustness (BUG-0001, BUG-0002, FEAT-0011)."""

import threading
import time
from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select

import ledger.ingest.service as ingest
from ledger.config import Settings
from ledger.ingest.balance import BalanceRow, check_balance_continuity
from ledger.models import Import, Transaction
from tests.helpers import bank_csv, bank_line, commit, make_account, preview

CARD = (
    b"Transaction Date,Post Date,Description,Category,Type,Amount,Memo\r\n"
    b"01/10/2026,01/10/2026,SHOP,Shopping,Sale,-5.00,\r\n"
)


def _slow_planner(monkeypatch: pytest.MonkeyPatch) -> None:
    """Widen the window between planning and writing, as a slow disk would."""
    real = ingest.plan_import

    def slow(*a, **k):  # type: ignore[no-untyped-def]
        plan = real(*a, **k)
        time.sleep(0.3)
        return plan

    monkeypatch.setattr(ingest, "plan_import", slow)


def _commit_in_threads(app: FastAPI, settings: Settings, tokens: list[str]) -> list[object]:
    out: list[object] = [None] * len(tokens)

    def run(i: int, token: str) -> None:
        with app.state.sessionmaker() as s:
            try:
                out[i] = ingest.commit_staged(s, settings, token, None)
            except ingest.IngestError as e:
                out[i] = e

    threads = [threading.Thread(target=run, args=(i, t)) for i, t in enumerate(tokens)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return out


def test_concurrent_overlapping_commits_do_not_duplicate_rows(
    client: TestClient, app: FastAPI, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_account(client, "0001")
    shared = [
        bank_line(f"01/0{d}/2026", f"SHOP {d}", "-1.00", balance=f"{100 - d}.00")
        for d in range(1, 6)
    ]
    a = ingest.stage_upload(settings, "Chase0001_Activity_a.csv", bank_csv(*shared))
    b = ingest.stage_upload(
        settings,
        "Chase0001_Activity_b.csv",
        bank_csv(bank_line("01/09/2026", "LATER", "-1.00", balance="94.00"), *shared),
    )
    _slow_planner(monkeypatch)
    results = _commit_in_threads(app, settings, [a, b])
    assert all(isinstance(r, Import) for r in results), results
    with app.state.sessionmaker() as s:
        assert s.scalar(select(func.count()).select_from(Transaction)) == 6
        for imp in s.scalars(select(Import)):
            assert (settings.data_dir / imp.stored_path).is_file()


def test_same_file_committed_twice_at_once_keeps_the_winners_archive(
    client: TestClient, app: FastAPI, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_account(client, "0001")
    data = bank_csv(bank_line("01/05/2026", "SHOP", "-1.00", balance="99.00"))
    tokens = [ingest.stage_upload(settings, "Chase0001_Activity_a.csv", data) for _ in range(2)]
    _slow_planner(monkeypatch)
    results = _commit_in_threads(app, settings, tokens)
    ok = [r for r in results if isinstance(r, Import)]
    failed = [r for r in results if isinstance(r, ingest.IngestError)]
    assert len(ok) == 1 and len(failed) == 1 and "already imported" in str(failed[0])
    assert (settings.data_dir / ok[0].stored_path).is_file()


def test_unexpected_error_fails_only_its_batch_item(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_account(client, "0001")
    make_account(client, "0002")
    [p1, p2] = preview(
        client,
        (
            "Chase0001_Activity_a.csv",
            bank_csv(bank_line("01/05/2026", "A", "-1.00", balance="9.00")),
        ),
        (
            "Chase0002_Activity_a.csv",
            bank_csv(bank_line("01/05/2026", "B", "-1.00", balance="9.00")),
        ),
    )
    real = ingest.commit_staged

    def flaky(session, settings, token, account_id):  # type: ignore[no-untyped-def]
        if token == p2["token"]:
            raise RuntimeError("disk on fire")
        return real(session, settings, token, account_id)

    monkeypatch.setattr(ingest, "commit_staged", flaky)
    r1, r2 = commit(client, (p1["token"], None), (p2["token"], None))
    assert r1["ok"] is True
    assert r2["ok"] is False and "disk on fire" in r2["error"]


@pytest.mark.parametrize("name", ["..", ".", ""])
def test_odd_filenames_are_staged_as_upload_csv(settings: Settings, name: str) -> None:
    token = ingest.stage_upload(settings, name, b"x")
    [f] = [p for p in (settings.staging_dir / token).iterdir() if p.name != ingest.ORIGINAL_NAME]
    assert f.name == "upload.csv"


def test_preview_notices_for_kind_and_last4_mismatch(client: TestClient) -> None:
    chk = make_account(client, "0001")
    make_account(client, "0002", kind="savings")
    [p] = preview(client, ("Chase0009_Activity_a.csv", CARD))
    r = client.post("/api/imports/repreview", json={"token": p["token"], "account_id": chk})
    notices = r.json()["notices"]
    assert any("card" in n and "checking" in n for n in notices), notices
    assert any("0009" in n and "0001" in n for n in notices), notices
    [ok] = preview(
        client,
        (
            "Chase0001_Activity_a.csv",
            bank_csv(bank_line("01/05/2026", "A", "-1.00", balance="9.00")),
        ),
    )
    assert ok["notices"] == []


def test_coverage_suggests_next_export_start(client: TestClient) -> None:
    acct = make_account(client, "0001")
    [p] = preview(
        client,
        (
            "Chase0001_Activity_a.csv",
            bank_csv(bank_line("03/20/2026", "A", "-1.00", balance="9.00")),
        ),
    )
    commit(client, (p["token"], None))
    cov = next(c for c in client.get("/api/accounts/coverage").json() if c["account_id"] == acct)
    assert cov["next_export_from"] == "2026-03-13"


def test_balance_check_day_split_across_imports_has_no_false_gap() -> None:
    # BUG-0002: the newer file carries the day's earlier row with a lower row_index.
    def r(day: int, amount: int, bal: int, idx: int, imp: int) -> BalanceRow:
        return BalanceRow(date(2026, 3, day), amount, bal, idx, imp)

    rows = [
        r(1, -500, 48500, 5, 1),  # the day's last row
        r(1, -2000, 49000, 0, 2),  # earlier on the same day, from the newer file
        r(2, 1000, 49500, 4, 1),
    ]
    assert check_balance_continuity(rows) == []


@pytest.mark.parametrize(
    ("given", "kept"),
    [
        ("Chase0001_" + "x" * 300 + ".csv", None),  # shortened, keeps prefix and extension
        ("statement.csv.", "statement.csv"),
        ("  spaced.csv  ", "spaced.csv"),
        ("CON", "upload.csv"),
        ("nul.csv", "upload.csv"),
    ],
)
def test_upload_names_are_made_safe(settings: Settings, given: str, kept: str | None) -> None:
    # BUG-0011: long names failed the batch or the commit; Windows names misbehaved.
    token = ingest.stage_upload(settings, given, b"x")
    [f] = [p for p in (settings.staging_dir / token).iterdir() if p.name != ingest.ORIGINAL_NAME]
    if kept is None:
        assert f.name.startswith("Chase0001_") and f.name.endswith(".csv")
        assert len(f.name.encode()) <= ingest.MAX_NAME_BYTES
    else:
        assert f.name == kept


def test_failed_archive_copy_leaves_no_partial_file(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    # BUG-0011: the copy ran outside the try, so a disk-full copy left a partial archive.
    make_account(client, "0001")
    token = ingest.stage_upload(
        settings,
        "Chase0001_Activity_a.csv",
        bank_csv(bank_line("01/05/2026", "A", "-1.00", balance="9.00")),
    )

    def broken_copy(src, dst):  # type: ignore[no-untyped-def]
        with open(dst, "wb") as f:
            f.write(b"partial")
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(ingest.shutil, "copyfile", broken_copy)
    with client.app.state.sessionmaker() as s, pytest.raises(OSError):  # type: ignore[attr-defined]
        ingest.commit_staged(s, settings, token, None)
    assert [p for p in (settings.data_dir / "uploads").rglob("*") if p.is_file()] == []


def test_external_account_file_is_a_preview_error(client: TestClient) -> None:
    # BUG-0011: it previewed as Ready, then failed at commit.
    make_account(client, "0009", kind="external")
    [p] = preview(
        client,
        (
            "Chase0009_Activity_a.csv",
            bank_csv(bank_line("01/05/2026", "A", "-1.00", balance="9.00")),
        ),
    )
    assert p["error"] is not None and "external" in p["error"]


def test_unexpected_error_text_is_one_short_line(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_account(client, "0001")
    [p] = preview(
        client,
        (
            "Chase0001_Activity_a.csv",
            bank_csv(bank_line("01/05/2026", "A", "-1.00", balance="9.00")),
        ),
    )

    def boom(*a, **k):  # type: ignore[no-untyped-def]
        raise RuntimeError("disk on fire\n[SQL: SELECT secret]\n[parameters: (1,)]")

    monkeypatch.setattr(ingest, "commit_staged", boom)
    [r] = commit(client, (p["token"], None))
    assert r["ok"] is False and "disk on fire" in r["error"] and "[SQL" not in r["error"]


def test_an_overlong_extension_is_capped_too() -> None:
    name = ingest.safe_upload_name("a." + "x" * 100)
    assert len(name.encode()) <= ingest.MAX_NAME_BYTES


def test_duplicate_file_constraint_message_names_the_file(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    # BUG-0011: the unique-sha256 path (several processes) said "This file" with no name.
    make_account(client, "0001")
    data = bank_csv(bank_line("01/05/2026", "SHOP", "-1.00", balance="99.00"))
    a = ingest.stage_upload(settings, "Chase0001_Activity_a.csv", data)
    b = ingest.stage_upload(settings, "Chase0001_Activity_copy.csv", data)
    with client.app.state.sessionmaker() as s:  # type: ignore[attr-defined]
        ingest.commit_staged(s, settings, a, None)
    real = ingest._analyze

    def stale(*args, **kw):  # type: ignore[no-untyped-def]
        an = real(*args, **kw)
        an.preview.already_imported = False  # another process hadn't committed yet
        return an

    monkeypatch.setattr(ingest, "_analyze", stale)
    with client.app.state.sessionmaker() as s, pytest.raises(ingest.IngestError) as e:  # type: ignore[attr-defined]
        ingest.commit_staged(s, settings, b, None)
    assert "Chase0001_Activity_copy.csv" in str(e.value) and "already imported" in str(e.value)


def test_balance_check_split_day_right_after_a_gap() -> None:
    # BUG-0011 / BUG-0002: after a gap, a day split across imports resyncs on its true end.
    def r(day: int, amount: int, bal: int, idx: int, imp: int) -> BalanceRow:
        return BalanceRow(date(2026, 3, day), amount, bal, idx, imp)

    rows = [
        r(1, -100, 50000, 3, 1),
        # 03-02 is missing (a gap); 03-05 splits across two files
        r(5, -500, 48500, 5, 1),  # the day's last row
        r(5, -2000, 49000, 0, 2),  # earlier that day, from the newer file
        r(6, 1000, 49500, 4, 1),
    ]
    gaps = check_balance_continuity(rows)
    assert [g.posted_date for g in gaps] == [date(2026, 3, 5)]  # the gap itself, nothing after


def test_shortened_name_has_no_trailing_dot_or_space() -> None:
    name = ingest.safe_upload_name("Chase0001_" + "x" * 53 + "." + "z" * 100)
    assert not name.endswith((".", " ")) and len(name.encode()) <= ingest.MAX_NAME_BYTES
