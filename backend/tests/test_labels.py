"""Label service: rules application, bulk labels with undo, impact, groups, progress."""

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ledger.labels import service
from ledger.labels.rules import RuleSpec
from ledger.models import Category, Payee, Rule, Tag, Transaction, TransactionTag
from tests.helpers import add_rows, bank_csv, bank_line, commit, make_account, preview


def _import(client: TestClient, name: str, *lines: str) -> None:
    [p] = preview(client, (name, bank_csv(*lines)))
    [r] = commit(client, (p["token"], None))
    assert r["ok"], r


def _rows(session: Session) -> dict[str, Transaction]:
    session.expire_all()
    return {t.raw_description: t for t in session.scalars(select(Transaction))}


def _cat(session: Session, name: str) -> int:
    cid = session.scalar(select(Category.id).where(Category.name == name))
    assert cid is not None
    return cid


def _tags(session: Session, txn_id: int) -> set[int]:
    return set(
        session.scalars(
            select(TransactionTag.tag_id).where(TransactionTag.transaction_id == txn_id)
        )
    )


@pytest.fixture
def acct(client: TestClient, session: Session) -> int:
    # Start without the seeded rules so each test controls the rule set.
    session.execute(delete(Rule))
    session.commit()
    return make_account(client, "0001")


def _rule(session: Session, value: str, **kw: object) -> Rule:
    base: dict[str, object] = {
        "name": value,
        "priority": 10,
        "match_field": "normalized_key",
        "match_op": "starts_with",
        "match_value": value,
        "add_tag_ids": [],
    }
    base.update(kw)
    rule = Rule(**base)
    session.add(rule)
    session.commit()
    return rule


LINES = (
    bank_line("03/02/2026", "FRESH MART #5001 SPRINGFIELD IL 03/01", "-42.10", balance="957.90"),
    bank_line(
        "03/03/2026", "FRESH MART FUEL #214 SPRINGFIELD IL 03/02", "-30.00", balance="927.90"
    ),
    bank_line("03/04/2026", "WENDY'S #88 SPRINGFIELD IL 03/03", "-9.50", balance="918.40"),
)


def test_rules_label_unprocessed_rows_as_auto(
    client: TestClient, session: Session, acct: int
) -> None:
    rule = _rule(session, "FRESH MART", set_category_id=_cat(session, "Groceries"))
    _import(client, "Chase0001_Activity_a.csv", *LINES)  # commit applies rules
    rows = _rows(session)
    king = rows[LINES[0].split('"')[1]]
    assert (king.label_state, king.rule_id, king.category_id) == (
        "auto",
        rule.id,
        _cat(session, "Groceries"),
    )
    wendys = rows[LINES[2].split('"')[1]]
    assert (wendys.label_state, wendys.category_id) == ("unprocessed", None)


def test_reviewed_rows_and_notes_are_untouched(
    client: TestClient, session: Session, acct: int
) -> None:
    _import(client, "Chase0001_Activity_a.csv", *LINES)
    king = _rows(session)[LINES[0].split('"')[1]]
    service.label(session, [king.id], category_id=_cat(session, "Dining"))
    service.set_note(session, king.id, "birthday cake")
    session.commit()
    _rule(session, "FRESH MART", set_category_id=_cat(session, "Groceries"))
    service.apply_rules(session)
    session.commit()
    king = _rows(session)[LINES[0].split('"')[1]]
    assert (king.label_state, king.category_id, king.note) == (
        "reviewed",
        _cat(session, "Dining"),
        "birthday cake",
    )


def test_disabling_or_deleting_rule_reverts_rows(
    client: TestClient, session: Session, acct: int
) -> None:
    rule = _rule(session, "FRESH MART", set_category_id=_cat(session, "Groceries"))
    _import(client, "Chase0001_Activity_a.csv", *LINES)
    service.set_note(session, _rows(session)[LINES[0].split('"')[1]].id, "kept")
    rule.enabled = False
    service.apply_rules(session)
    session.commit()
    king = _rows(session)[LINES[0].split('"')[1]]
    assert (king.label_state, king.category_id, king.rule_id, king.note) == (
        "unprocessed",
        None,
        None,
        "kept",
    )
    rule.enabled = True
    service.apply_rules(session)
    session.delete(rule)
    session.flush()
    service.apply_rules(session)
    session.commit()
    assert _rows(session)[LINES[0].split('"')[1]].label_state == "unprocessed"


def test_payee_default_category_and_rule_tags(
    client: TestClient, session: Session, acct: int
) -> None:
    payee = Payee(name="Fresh Mart", default_category_id=_cat(session, "Groceries"))
    tag = Tag(name="food")
    session.add_all([payee, tag])
    session.commit()
    _rule(session, "FRESH MART", set_payee_id=payee.id, add_tag_ids=[tag.id, 9999])
    _import(client, "Chase0001_Activity_a.csv", *LINES)
    king = _rows(session)[LINES[0].split('"')[1]]
    assert (king.payee_id, king.category_id) == (payee.id, _cat(session, "Groceries"))
    assert _tags(session, king.id) == {tag.id}


def test_overwrite_ids_relabel_reviewed_rows(
    client: TestClient, session: Session, acct: int
) -> None:
    _import(client, "Chase0001_Activity_a.csv", *LINES)
    king = _rows(session)[LINES[0].split('"')[1]]
    service.label(session, [king.id], category_id=_cat(session, "Dining"))
    session.commit()
    rule = _rule(session, "FRESH MART", set_category_id=_cat(session, "Groceries"))
    service.apply_rules(session, overwrite_ids=[king.id])
    session.commit()
    king = _rows(session)[LINES[0].split('"')[1]]
    assert (king.label_state, king.rule_id, king.category_id) == (
        "auto",
        rule.id,
        _cat(session, "Groceries"),
    )


def test_label_and_restore_round_trip(client: TestClient, session: Session, acct: int) -> None:
    rule = _rule(session, "FRESH MART", set_category_id=_cat(session, "Groceries"))
    _import(client, "Chase0001_Activity_a.csv", *LINES)
    a, b, c = (t.id for t in sorted(_rows(session).values(), key=lambda t: t.id))
    old_tag, new_tag = Tag(name="old"), Tag(name="new")
    session.add_all([old_tag, new_tag])
    session.flush()
    # A hand tag makes the row reviewed (rules own non-reviewed rows, and undo re-applies
    # them, so a hand tag on a non-reviewed row can't exist).
    service.label(session, [c], add_tag_ids=[old_tag.id])
    session.commit()
    before = {t.id: (t.label_state, t.rule_id, t.category_id) for t in _rows(session).values()}

    payee = Payee(name="Grocer")
    session.add(payee)
    session.flush()
    snaps, _ = service.label(
        session,
        [a, b, c],
        payee_id=payee.id,
        category_id=_cat(session, "Dining"),
        add_tag_ids=[new_tag.id],
        remove_tag_ids=[old_tag.id],
    )
    session.commit()
    after = _rows(session)
    assert {t.label_state for t in after.values()} == {"reviewed"}
    assert _tags(session, c) == {new_tag.id}

    service.restore(session, snaps)
    session.commit()
    now = {t.id: (t.label_state, t.rule_id, t.category_id) for t in _rows(session).values()}
    assert now == before
    assert before[a] == ("auto", rule.id, _cat(session, "Groceries"))
    assert _tags(session, c) == {old_tag.id}
    assert _tags(session, a) == set()


def test_reset_reapplies_rules(client: TestClient, session: Session, acct: int) -> None:
    rule = _rule(session, "FRESH MART", set_category_id=_cat(session, "Groceries"))
    _import(client, "Chase0001_Activity_a.csv", *LINES)
    ids = [t.id for t in _rows(session).values()]
    service.label(session, ids, category_id=_cat(session, "Dining"))
    service.label(session, ids, state="unprocessed")
    session.commit()
    states = {(t.label_state, t.rule_id) for t in _rows(session).values()}
    assert states == {("auto", rule.id), ("unprocessed", None)}


def test_unknown_ids_are_rejected(client: TestClient, session: Session, acct: int) -> None:
    _import(client, "Chase0001_Activity_a.csv", *LINES)
    ids = [t.id for t in _rows(session).values()]
    with pytest.raises(service.LabelError, match="category"):
        service.label(session, ids, category_id=9999)
    with pytest.raises(service.LabelError, match="transaction"):
        service.label(session, [9999], category_id=None)


def test_rule_impact_buckets(client: TestClient, session: Session, acct: int) -> None:
    groceries, dining = _cat(session, "Groceries"), _cat(session, "Dining")
    earlier = _rule(session, "FRESH MART FUEL", priority=1, set_category_id=_cat(session, "Gas"))
    _import(
        client,
        "Chase0001_Activity_a.csv",
        *LINES,
        bank_line("03/05/2026", "FRESH MART #9 SHELBYVILLE IL", "-5.00", balance="913.40"),
        bank_line("03/06/2026", "FRESH MART #10 SHELBYVILLE IL", "-6.00", balance="907.40"),
    )
    rows = _rows(session)
    service.label(session, [rows["FRESH MART #9 SHELBYVILLE IL"].id], category_id=groceries)
    service.label(session, [rows["FRESH MART #10 SHELBYVILLE IL"].id], category_id=dining)
    session.commit()

    spec = RuleSpec(
        id=0,
        priority=99,
        match_field="normalized_key",
        match_op="starts_with",
        match_value="FRESH MART",
        set_category_id=groceries,
    )
    impact = service.rule_impact(session, spec)
    assert impact.count == 4
    assert impact.sum_cents == -(4210 + 3000 + 500 + 600)
    assert (impact.new_label, impact.already_same, impact.reviewed_different) == (1, 1, 1)
    assert impact.earlier_rule_wins == 1
    assert {s.bucket for s in impact.sample} == {
        "new_label",
        "already_same",
        "reviewed_different",
        "earlier_rule",
    }
    assert impact.reviewed_different_ids == [rows["FRESH MART #10 SHELBYVILLE IL"].id]
    assert earlier.id is not None


def test_groups_exclude_transfers_and_reviewed(
    client: TestClient, session: Session, acct: int
) -> None:
    make_account(client, "0002", kind="savings")
    _import(
        client,
        "Chase0001_Activity_a.csv",
        *LINES,
        bank_line(
            "03/05/2026",
            "Online Transfer to SAV ...0002 transaction#: 77 03/05",
            "-50.00",
            "ACCT_XFER",
            balance="868.40",
        ),
        bank_line(
            "03/06/2026",
            "Online Transfer to SAV ...0009 transaction#: 78 03/06",
            "-10.00",
            "ACCT_XFER",
            balance="858.40",
        ),
    )
    _import(
        client,
        "Chase0002_Activity_a.csv",
        bank_line(
            "03/05/2026",
            "Online Transfer from CHK ...0001 transaction#: 77",
            "50.00",
            "ACCT_XFER",
            balance="50.00",
        ),
    )
    rows = _rows(session)
    wendys = rows[LINES[2].split('"')[1]]
    service.label(session, [wendys.id], category_id=_cat(session, "Dining"))
    session.commit()

    groups = {g.key: g for g in service.groups(session)}
    # the linked transfer is excluded, and so is the unpaired one: it waits in
    # Transfers › Unpaired (FEAT-0022)
    assert set(groups) == {"FRESH MART SPRINGFIELD", "FRESH MART FUEL SPRINGFIELD"}
    king = groups["FRESH MART SPRINGFIELD"]
    assert (king.count, king.sum_cents, king.account_ids) == (1, -4210, [acct])
    assert king.variants[0].text == "FRESH MART #5001 SPRINGFIELD IL"


def test_group_variants_and_suggestion(client: TestClient, session: Session, acct: int) -> None:
    _import(
        client,
        "Chase0001_Activity_a.csv",
        bank_line("03/02/2026", "FRESH MART #0080 SPRINGFIELD IL 03/01", "-1.00", balance="9"),
        bank_line("03/03/2026", "FRESH MART #0080 SPRINGFIELD IL 03/02", "-2.00", balance="7"),
        bank_line("03/04/2026", "FRESH MART #0099 SPRINGFIELD IL 03/03", "-3.00", balance="4"),
        bank_line("03/05/2026", "FRESH MART #0099 SPRINGFIELD IL 03/04", "-1.50", balance="2.5"),
        bank_line("03/06/2026", "FRESH MART #0099 SPRINGFIELD IL 03/05", "-0.50", balance="2"),
    )
    rows = sorted(_rows(session).values(), key=lambda t: t.id)
    service.label(session, [rows[3].id, rows[4].id], category_id=_cat(session, "Groceries"))
    session.commit()
    [g] = service.groups(session)
    assert [(v.text, v.count, v.sum_cents) for v in g.variants] == [
        ("FRESH MART #0080 SPRINGFIELD IL", 2, -300),
        ("FRESH MART #0099 SPRINGFIELD IL", 1, -300),
    ]
    assert sorted(g.ids) == [rows[0].id, rows[1].id, rows[2].id]
    assert g.suggestion is not None
    assert (g.suggestion.category_id, g.suggestion.count) == (_cat(session, "Groceries"), 2)


def test_progress_counts(client: TestClient, session: Session, acct: int) -> None:
    _rule(session, "WENDY'S", set_category_id=_cat(session, "Dining"))
    _import(client, "Chase0001_Activity_a.csv", *LINES)
    king = _rows(session)[LINES[0].split('"')[1]]
    service.label(session, [king.id], category_id=_cat(session, "Groceries"))
    session.commit()
    p = service.progress(session)
    assert (p.total, p.reviewed, p.auto, p.unprocessed, p.transfers) == (3, 1, 1, 1, 0)
    assert [(a.account_id, a.total, a.unprocessed) for a in p.accounts] == [(acct, 3, 1)]


def test_pending_row_keeps_labels_when_it_posts(
    client: TestClient, session: Session, acct: int
) -> None:
    _import(
        client,
        "Chase0001_Activity_a.csv",
        bank_line("03/02/2026", "FRESH MART #5001 SPRINGFIELD IL", "-42.10"),  # pending
    )
    [pending] = _rows(session).values()
    service.label(session, [pending.id], category_id=_cat(session, "Groceries"))
    service.set_note(session, pending.id, "weekly shop")
    session.commit()
    _import(
        client,
        "Chase0001_Activity_b.csv",
        bank_line("03/03/2026", "FRESH MART #5001 SPRINGFIELD IL 03/02", "-42.10", balance="1"),
    )
    [posted] = _rows(session).values()
    assert posted.id == pending.id and posted.status == "posted"
    assert (posted.category_id, posted.note, posted.label_state) == (
        _cat(session, "Groceries"),
        "weekly shop",
        "reviewed",
    )


def test_seeded_rules_label_payroll_and_interest(client: TestClient, session: Session) -> None:
    make_account(client, "0001")
    _import(
        client,
        "Chase0001_Activity_a.csv",
        bank_line(
            "03/02/2026", "ACME CORP PAYROLL PPD ID: 123", "2000.00", "ACH_CREDIT", balance="2000"
        ),
        bank_line("03/31/2026", "INTEREST PAYMENT", "0.12", "MISC_CREDIT", balance="2000.12"),
        bank_line("03/31/2026", "MONTHLY SERVICE FEE", "-12.00", "FEE_TRANSACTION", "1988.12"),
    )
    cats = {t.raw_description: t.category_id for t in _rows(session).values()}
    assert cats == {
        "ACME CORP PAYROLL PPD ID: 123": _cat(session, "Paycheck"),
        "INTEREST PAYMENT": _cat(session, "Interest"),
        "MONTHLY SERVICE FEE": _cat(session, "Fees"),
    }


@pytest.mark.parametrize(
    ("raw", "variant"),
    [
        ("AMAZON MKTPL*7Q1234X Amzn.com/bill WA        08/17", "AMAZON MKTPL* AMZN.COM/BILL WA"),
        ("FRESH MART #0080 SPRINGFIELD IL 03/01", "FRESH MART #0080 SPRINGFIELD IL"),
        (
            "Online Transfer to CHK ...8104 transaction#: 12345678901 10/05",
            "ONLINE TRANSFER TO CHK ...8104",
        ),
        ("PHILLIPS 66 SPRINGFIELD IL", "PHILLIPS 66 SPRINGFIELD IL"),
        ("WL *STEAM PURCHASE 425-8899642 WA", "WL *STEAM PURCHASE WA"),
        ("TACO BELL 555-555-0103 IL", "TACO BELL IL"),
    ],
)
def test_variant_text(raw: str, variant: str) -> None:
    assert service.variant_text(raw) == variant


def test_review_groups_skip_liability_rows(client: TestClient, session: Session) -> None:
    loan = client.post(
        "/api/accounts", json={"last4": None, "name": "Car loan", "kind": "liability"}
    ).json()["id"]
    add_rows(session, loan, [(date(2026, 3, 5), "Payment", 30000)])
    assert service.groups(session) == []


def test_progress_skips_liability_rows(client: TestClient, session: Session, acct: int) -> None:
    loan = client.post(
        "/api/accounts", json={"last4": None, "name": "Car loan", "kind": "liability"}
    ).json()["id"]
    add_rows(session, loan, [(date(2026, 3, m), "Payment", 30000) for m in range(1, 13)])
    _import(client, "Chase0001_Activity_a.csv", *LINES)
    p = service.progress(session)
    assert p.total == len(LINES) and loan not in {a.account_id for a in p.accounts}
