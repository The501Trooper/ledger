"""HTTP API for recurring series (plan M7)."""

from fastapi.testclient import TestClient

from tests.helpers import commit, make_account, preview

CARD_HEADER = b"Transaction Date,Post Date,Description,Category,Type,Amount,Memo\r\n"


def _setup(client: TestClient) -> None:
    make_account(client, "0009", kind="credit")
    body = (
        CARD_HEADER
        + b"".join(
            f"{m:02d}/07/2026,{m:02d}/07/2026,STREAMFLIX,Shopping,Sale,-15.49,\r\n".encode()
            for m in (1, 2, 3, 4)
        )
        + b"04/20/2026,04/20/2026,CORNER STORE,Shopping,Sale,-3.00,\r\n"
    )
    [p] = preview(client, ("Chase0009_Activity_a.csv", body))
    [r] = commit(client, (p["token"], None))
    assert r["ok"], r


def test_list_detail_state_and_members_filter(client: TestClient) -> None:
    _setup(client)
    lst = client.get("/api/recurring").json()
    [s] = lst["series"]
    assert (s["name"], s["cadence"], s["state"], s["count"], s["expected_cents"]) == (
        "STREAMFLIX",
        "monthly",
        "detected",
        4,
        -1549,
    )
    assert s["next_expected_date"] == "2026-05-07"
    assert (lst["counts"], lst["late_count"]) == (
        {"detected": 1, "confirmed": 0, "dismissed": 0},
        0,
    )
    d = client.get(f"/api/recurring/{s['id']}").json()
    assert [m["posted_date"] for m in d["members"]] == [
        "2026-04-07",
        "2026-03-07",
        "2026-02-07",
        "2026-01-07",
    ]
    rows = client.get("/api/transactions", params={"recurring_series_id": s["id"]}).json()
    assert rows["total"] == 4
    r = client.post(f"/api/recurring/{s['id']}/state", json={"state": "confirmed"})
    assert r.status_code == 200 and r.json()["state"] == "confirmed"
    assert client.get("/api/recurring").json()["confirmed_annual_cents"] == -1549 * 12
    assert client.post(f"/api/recurring/{s['id']}/state", json={"state": "x"}).status_code == 422
    assert client.post("/api/recurring/999/state", json={"state": "dismissed"}).status_code == 404
    assert client.get("/api/recurring/999").status_code == 404


def test_redetect(client: TestClient) -> None:
    _setup(client)
    r = client.post("/api/recurring/detect").json()
    assert r == {"created": 0, "updated": 1, "removed": 0}
