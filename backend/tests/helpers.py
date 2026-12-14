import uuid
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from ledger.models import Import, Transaction

FIX = Path(__file__).parent / "fixtures"
BANK_HEADER = "Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #"


def bank_line(
    day: str, desc: str, amount: str, type_: str = "DEBIT_CARD", balance: str | None = None
) -> str:
    details = "DEBIT" if amount.startswith("-") else "CREDIT"
    return f'{details},{day},"{desc}",{amount},{type_},{balance if balance is not None else " "},,'


def bank_csv(*lines: str) -> bytes:
    return ("\r\n".join([BANK_HEADER, *lines]) + "\r\n").encode()


def preview(client: TestClient, *files: tuple[str, bytes]) -> list[dict]:  # type: ignore[type-arg]
    res = client.post(
        "/api/imports/preview", files=[("files", (name, data, "text/csv")) for name, data in files]
    )
    assert res.status_code == 200, res.text
    return res.json()  # type: ignore[no-any-return]


def commit(client: TestClient, *items: tuple[str, int | None]) -> list[dict]:  # type: ignore[type-arg]
    res = client.post(
        "/api/imports/commit", json={"items": [{"token": t, "account_id": a} for t, a in items]}
    )
    assert res.status_code == 200, res.text
    return res.json()  # type: ignore[no-any-return]


def make_account(client: TestClient, last4: str, kind: str = "checking") -> int:
    res = client.post("/api/accounts", json={"last4": last4, "name": f"Acct {last4}", "kind": kind})
    assert res.status_code == 201, res.text
    return int(res.json()["id"])


def add_rows(
    session: Session, account_id: int, rows: list[tuple[date, str, int]], key: str | None = None
) -> list[int]:
    """Insert posted rows straight through the ORM (for accounts no importer feeds)."""
    imp = Import(
        account_id=account_id,
        original_filename="x.csv",
        stored_path="x",
        sha256=uuid.uuid4().hex * 2,
        parser="test",
    )
    session.add(imp)
    session.flush()
    out = []
    for i, (d, desc, cents) in enumerate(rows):
        t = Transaction(
            account_id=account_id,
            import_id=imp.id,
            posted_date=d,
            raw_description=desc,
            amount_cents=cents,
            dedupe_key=f"{account_id}|{d}|{cents}|{i}",
            normalized_key=key or desc.upper(),
            status="posted",
        )
        session.add(t)
        session.flush()
        out.append(t.id)
    session.commit()
    return out
