"""Review › Pending: pending charges that never posted (FEAT-0012)."""

from datetime import date

import pytest
from fastapi.testclient import TestClient

from tests.helpers import bank_csv, bank_line, commit, make_account, preview

HOLD = bank_line("03/05/2026", "MYSTERY HOLD", "-12.00", "MISC_DEBIT")  # no balance: pending
BASE = bank_line("03/04/2026", "COFFEE", "-1.00", balance="100.00")


def _import(client: TestClient, name: str, *lines: str) -> None:
    [p] = preview(client, (name, bank_csv(*lines)))
    [r] = commit(client, (p["token"], None))
    assert r["ok"], r


@pytest.fixture
def stale(client: TestClient) -> int:
    make_account(client, "0003")
    _import(client, "Chase0003_Activity_a.csv", HOLD, BASE)
    # A newer file up to 03-20 never confirms the hold, so it's flagged as never posted.
    _import(
        client,
        "Chase0003_Activity_b.csv",
        bank_line("03/20/2026", "GROCER", "-5.00", balance="95.00"),
        BASE,
    )
    [row] = client.get("/api/review/pending").json()
    return int(row["id"])


def _visible(client: TestClient) -> dict[str, int]:
    return {
        "grid": client.get("/api/transactions").json()["total"],
        "summary_pending": client.get("/api/analytics/summary").json()["pending_count"],
        "balances_pending": client.get("/api/analytics/balances").json()["accounts"][0][
            "pending_cents"
        ],
        "progress": client.get("/api/review/progress").json()["total"],
    }


def test_stale_pending_is_listed_with_age(client: TestClient, stale: int) -> None:
    [row] = client.get("/api/review/pending").json()
    assert (row["raw_description"], row["amount_cents"], row["account_last4"]) == (
        "MYSTERY HOLD",
        -1200,
        "0003",
    )
    assert row["age_days"] == (date.today() - date(2026, 3, 5)).days
    assert row["account_name"] == "Acct 0003"  # for the "show accounts as" choice


def test_dismiss_hides_everywhere_and_restore_undoes(client: TestClient, stale: int) -> None:
    before = _visible(client)
    # Balances leave out never-posted charges anyway (BUG-0006); they live on this tab.
    assert before == {"grid": 3, "summary_pending": 1, "balances_pending": 0, "progress": 3}
    r = client.post("/api/review/pending/dismiss", json={"ids": [stale]})
    assert r.status_code == 200 and r.json() == {"ids": [stale]}
    assert client.get("/api/review/pending").json() == []
    assert _visible(client) == {
        "grid": 2,
        "summary_pending": 0,
        "balances_pending": 0,
        "progress": 2,
    }
    client.post("/api/review/pending/restore", json={"ids": [stale]})
    assert _visible(client) == before
    assert [r["id"] for r in client.get("/api/review/pending").json()] == [stale]


def test_keep_waiting_unlists_until_the_next_import_reflags(client: TestClient, stale: int) -> None:
    client.post("/api/review/pending/keep", json={"ids": [stale]})
    assert client.get("/api/review/pending").json() == []
    assert client.get("/api/transactions").json()["total"] == 3  # still a pending row
    _import(
        client,
        "Chase0003_Activity_c.csv",
        bank_line("03/25/2026", "GROCER", "-5.00", balance="90.00"),
        bank_line("03/20/2026", "GROCER", "-5.00", balance="95.00"),
    )
    assert [r["id"] for r in client.get("/api/review/pending").json()] == [stale]


def test_reimport_does_not_resurrect_a_dismissed_row(client: TestClient, stale: int) -> None:
    client.post("/api/review/pending/dismiss", json={"ids": [stale]})
    extra = bank_line("03/03/2026", "TEA", "-2.00", balance="101.00")
    _import(client, "Chase0003_Activity_a2.csv", HOLD, BASE, extra)  # the old file again
    assert client.get("/api/review/pending").json() == []
    assert client.get("/api/transactions").json()["total"] == 3  # COFFEE, GROCER, TEA


def test_a_later_posted_match_undismisses(client: TestClient, stale: int) -> None:
    client.post("/api/review/pending/dismiss", json={"ids": [stale]})
    _import(
        client,
        "Chase0003_Activity_d.csv",
        bank_line("03/07/2026", "MYSTERY HOLD", "-12.00", "DEBIT_CARD", "88.00"),
    )
    items = client.get("/api/transactions", params={"q": "MYSTERY"}).json()["items"]
    assert [(t["id"], t["status"]) for t in items] == [(stale, "posted")]


def test_only_pending_rows_can_be_dismissed(client: TestClient, stale: int) -> None:
    posted = next(
        t["id"] for t in client.get("/api/transactions").json()["items"] if t["status"] == "posted"
    )
    r = client.post("/api/review/pending/dismiss", json={"ids": [posted]})
    assert r.status_code == 422


def test_rule_preview_ignores_dismissed_rows(client: TestClient, stale: int) -> None:
    # Review: a dismissed charge reappeared in the rule editor's count, sum and sample.
    groceries = next(
        c["id"]
        for g in client.get("/api/categories").json()
        for c in g["categories"]
        if c["name"] == "Groceries"
    )
    body = {
        "match_field": "raw_description",
        "match_op": "contains",
        "match_value": "MYSTERY",
        "set_category_id": groceries,
    }
    assert client.post("/api/rules/preview", json=body).json()["count"] == 1
    client.post("/api/review/pending/dismiss", json={"ids": [stale]})
    r = client.post("/api/rules/preview", json=body).json()
    assert (r["count"], r["sum_cents"]) == (0, 0)


def test_pending_actions_wait_for_an_import_and_never_touch_posted_rows(
    client: TestClient, stale: int
) -> None:
    # Review: a Dismiss racing a commit that posts the row left status=posted with
    # dismissed_at set, hiding a real charge with no undo.
    import threading

    from sqlalchemy import update

    import ledger.ingest.service as ingest
    from ledger.models import Transaction

    app = client.app
    done = threading.Event()
    result: list[int] = []

    def dismiss() -> None:
        r = client.post("/api/review/pending/dismiss", json={"ids": [stale]})
        result.append(r.status_code)
        done.set()

    with ingest.WRITE_LOCK:  # an import is committing
        t = threading.Thread(target=dismiss)
        t.start()
        assert not done.wait(0.3)  # the dismiss waits for it
        with app.state.sessionmaker() as s:  # the import posts the row
            s.execute(update(Transaction).where(Transaction.id == stale).values(status="posted"))
            s.commit()
    t.join(5)
    assert result == [422]  # no longer pending
    with app.state.sessionmaker() as s:
        row = s.get(Transaction, stale)
        assert row is not None and (row.status, row.dismissed_at) == ("posted", None)


def test_actions_only_apply_to_rows_in_the_right_state(client: TestClient, stale: int) -> None:
    # BUG-0010: dismiss accepted unflagged rows, keep accepted dismissed ones (later
    # imports then warned "see Review" while the tab was empty), restore anything.
    # Restore is a safe no-op on a row that is not dismissed (repeatable undo).
    assert client.post("/api/review/pending/restore", json={"ids": [stale]}).status_code == 200
    r = client.post("/api/review/pending/dismiss", json={"ids": [stale, stale]})
    assert r.status_code == 200 and r.json() == {"ids": [stale]}
    from ledger.models import Transaction

    with client.app.state.sessionmaker() as s:  # type: ignore[attr-defined]
        first = s.get(Transaction, stale).dismissed_at  # type: ignore[union-attr]
    assert client.post("/api/review/pending/dismiss", json={"ids": [stale]}).status_code == 422
    assert client.post("/api/review/pending/keep", json={"ids": [stale]}).status_code == 422
    with client.app.state.sessionmaker() as s:  # type: ignore[attr-defined]
        assert s.get(Transaction, stale).dismissed_at == first  # type: ignore[union-attr]
    assert client.post("/api/review/pending/restore", json={"ids": [stale]}).status_code == 200
    client.post("/api/review/pending/keep", json={"ids": [stale]})
    # Now unflagged: it can't be dismissed until an import flags it again.
    assert client.post("/api/review/pending/dismiss", json={"ids": [stale]}).status_code == 422


def test_rule_match_counts_ignore_dismissed_rows(client: TestClient, stale: int) -> None:
    # BUG-0010: the Rules page counted a dismissed row as a match.
    groceries = next(
        c["id"]
        for g in client.get("/api/categories").json()
        for c in g["categories"]
        if c["name"] == "Groceries"
    )
    r = client.post(
        "/api/rules",
        json={
            "name": "Hold",
            "match_field": "raw_description",
            "match_op": "contains",
            "match_value": "MYSTERY",
            "set_category_id": groceries,
        },
    ).json()

    def count() -> int:
        rules = client.get("/api/rules").json()
        return int(next(x for x in rules if x["id"] == r["id"])["match_count"])

    assert count() == 1
    client.post("/api/review/pending/dismiss", json={"ids": [stale]})
    assert count() == 0


def test_restore_is_safe_to_repeat(client: TestClient, stale: int) -> None:
    # Review of BUG-0010: a repeated Ctrl+Z (or a row revived before Undo) failed with 422.
    client.post("/api/review/pending/dismiss", json={"ids": [stale]})
    assert client.post("/api/review/pending/restore", json={"ids": [stale]}).status_code == 200
    assert client.post("/api/review/pending/restore", json={"ids": [stale]}).status_code == 200
    assert [r["id"] for r in client.get("/api/review/pending").json()] == [stale]


def test_exact_key_revival_undismisses(client: TestClient, stale: int) -> None:
    # BUG-0010: the same line later posted (same date/description/amount) revives the row.
    client.post("/api/review/pending/dismiss", json={"ids": [stale]})
    _import(
        client,
        "Chase0003_Activity_e.csv",
        bank_line("03/05/2026", "MYSTERY HOLD", "-12.00", "MISC_DEBIT", "87.00"),
    )
    items = client.get("/api/transactions", params={"q": "MYSTERY"}).json()["items"]
    assert [(t["id"], t["status"]) for t in items] == [(stale, "posted")]


def test_recently_dismissed_list(client: TestClient, stale: int) -> None:
    # BUG-0010: undo only lasted while the tab was open; the list allows a later restore.
    assert client.get("/api/review/pending/dismissed").json() == []
    client.post("/api/review/pending/dismiss", json={"ids": [stale]})
    [row] = client.get("/api/review/pending/dismissed").json()
    assert row["id"] == stale and row["dismissed_at"]
    client.post("/api/review/pending/restore", json={"ids": [stale]})
    assert client.get("/api/review/pending/dismissed").json() == []
