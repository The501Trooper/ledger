"""Shared display settings: how accounts are labelled across the app."""

from fastapi.testclient import TestClient


def test_account_label_defaults_to_name_and_is_shared(client: TestClient) -> None:
    assert client.get("/api/settings/display").json() == {"account_label": "name"}
    r = client.put("/api/settings/display", json={"account_label": "both"})
    assert r.status_code == 200 and r.json() == {"account_label": "both"}
    assert client.get("/api/settings/display").json() == {"account_label": "both"}
    assert (
        client.put("/api/settings/display", json={"account_label": "nickname"}).status_code == 422
    )
