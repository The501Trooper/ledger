from fastapi.testclient import TestClient

from tests.helpers import FIX, bank_csv, bank_line, commit, make_account, preview


def load_fixture(client: TestClient) -> int:
    acct = make_account(client, "0001")
    [p] = preview(
        client,
        ("Chase0001_Activity_20260305.csv", (FIX / "Chase0001_Activity_20260305.csv").read_bytes()),
    )
    commit(client, (p["token"], None))
    return acct


def test_list_and_filters(client: TestClient) -> None:
    acct = load_fixture(client)
    page = client.get("/api/transactions").json()
    assert page["total"] == 6
    assert page["items"][0]["posted_date"] == "2026-03-05"
    assert page["items"][-1]["check_no"] == "101"
    assert client.get("/api/transactions", params={"q": "grocer"}).json()["total"] == 2
    assert client.get("/api/transactions", params={"status": "pending"}).json()["total"] == 1
    r = client.get("/api/transactions", params={"start": "2026-03-02", "end": "2026-03-03"})
    assert r.json()["total"] == 2
    assert client.get("/api/transactions", params={"account_id": acct + 99}).json()["total"] == 0
    paged = client.get("/api/transactions", params={"limit": 2, "offset": 2}).json()
    assert paged["total"] == 6 and len(paged["items"]) == 2
    assert client.get("/api/transactions", params={"limit": 501}).status_code == 422


def test_like_wildcards_are_literal(client: TestClient) -> None:
    load_fixture(client)
    assert client.get("/api/transactions", params={"q": "%"}).json()["total"] == 0
    assert client.get("/api/transactions", params={"q": "_"}).json()["total"] == 0


def test_coverage(client: TestClient) -> None:
    acct = make_account(client, "0002")
    make_account(client, "0003")
    make_account(client, "8106", kind="external")
    jan = bank_csv(
        bank_line("01/31/2026", "A", "-1.00", balance="1.00"),
        bank_line("01/01/2026", "A", "-1.00", balance="2.00"),
    )
    mar = bank_csv(
        bank_line("03/31/2026", "B", "-1.00", balance="1.00"),
        bank_line("03/01/2026", "B", "-1.00", balance="2.00"),
    )
    a, b = preview(client, ("Chase0002_Activity_jan.csv", jan), ("Chase0002_Activity_mar.csv", mar))
    commit(client, (a["token"], None), (b["token"], None))
    cov = {c["account_id"]: c for c in client.get("/api/accounts/coverage").json()}
    assert len(cov) == 2  # external excluded
    assert cov[acct]["ranges"] == [
        {"start": "2026-01-01", "end": "2026-01-31"},
        {"start": "2026-03-01", "end": "2026-03-31"},
    ]
    assert cov[acct]["gaps"] == [{"start": "2026-02-01", "end": "2026-02-28"}]
