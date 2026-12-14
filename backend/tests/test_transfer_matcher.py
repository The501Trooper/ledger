from datetime import date, timedelta
from itertools import count

from ledger.transfers.matcher import (
    AccountInfo,
    MatchTxn,
    NewLink,
    OneSidedLoan,
    counterparty_last4,
    is_transfer_like,
    loan_targets,
    match_transfers,
    upgrade_loan_links,
)

D = date(2026, 3, 10)
_ids = count(1)
ACCTS = [
    AccountInfo(1, "8101", "checking"),
    AccountInfo(2, "8102", "savings"),
    AccountInfo(3, "8103", "credit"),
    AccountInfo(4, "8106", "external"),
    AccountInfo(5, "8104", "checking"),
]


def t(acct: int, day: int, cents: int, desc: str, type_: str = "ACCT_XFER", **kw: bool) -> MatchTxn:
    return MatchTxn(
        id=next(_ids),
        account_id=acct,
        posted_date=D + timedelta(days=day),
        amount_cents=cents,
        description=desc,
        bank_type=type_,
        **kw,
    )


def xfer(acct: int, day: int, cents: int, other: str, ref: str, kind: str = "CHK") -> MatchTxn:
    direction = "to" if cents < 0 else "from"
    return t(
        acct, day, cents, f"Online Transfer {direction} {kind} ...{other} transaction#: {ref} 03/10"
    )


def test_parsers() -> None:
    assert counterparty_last4("Online Transfer to  SAV ...8102 transaction#: 1 03/10") == "8102"
    assert counterparty_last4("ODP TRANSFER TO CHECKING  ...8101") == "8101"
    assert counterparty_last4("Zelle payment to Pat 123") is None


def test_ref_pair_links_from_and_to() -> None:
    out_ = xfer(1, 0, -5000, "8102", "111", "SAV")
    in_ = xfer(2, 0, 5000, "8101", "111")
    assert match_transfers([in_, out_], ACCTS) == [NewLink(out_.id, in_.id, None, "txn_id", "111")]


def test_same_amount_same_day_pairs_by_own_ref() -> None:
    a_out, b_out = xfer(1, 0, -5000, "8102", "111", "SAV"), xfer(1, 0, -5000, "8102", "222", "SAV")
    a_in, b_in = xfer(2, 0, 5000, "8101", "111"), xfer(2, 0, 5000, "8101", "222")
    links = match_transfers([a_out, b_out, b_in, a_in], ACCTS)
    assert {(lk.from_id, lk.to_id, lk.bank_ref) for lk in links} == {
        (a_out.id, a_in.id, "111"),
        (b_out.id, b_in.id, "222"),
    }


def test_ref_same_account_or_same_sign_is_not_paired() -> None:
    a = xfer(1, 0, -5000, "8102", "111", "SAV")
    b = xfer(1, 0, 5000, "8102", "111", "SAV")  # same account
    c = xfer(2, 0, -5000, "8101", "333")
    d = xfer(5, 0, -5000, "8101", "333")  # same sign
    assert [lk for lk in match_transfers([a, b, c, d], ACCTS) if lk.method == "txn_id"] == []


def test_card_payment_nearest_date_wins() -> None:
    pay = t(1, 0, -10000, "Payment to Chase card ending in 8103 03/10", "LOAN_PMT")
    far = t(3, 4, 10000, "Payment Thank You-Mobile", "Payment")
    near = t(3, -1, 10000, "Payment Thank You-Mobile", "Payment")
    assert match_transfers([pay, far, near], ACCTS) == [
        NewLink(pay.id, near.id, None, "amount_date", None)
    ]


def test_card_payment_outside_window_or_other_amount_unmatched() -> None:
    pay = t(1, 0, -10000, "Payment to Chase card ending in 8103 03/10", "LOAN_PMT")
    late = t(3, 6, 10000, "Payment Thank You-Mobile", "Payment")
    other = t(3, 0, 9999, "Payment Thank You-Mobile", "Payment")
    assert match_transfers([pay, late, other], ACCTS) == []


def test_fallback_amount_date_for_transfer_without_ref() -> None:
    odp = t(2, 0, -24362, "ODP TRANSFER TO CHECKING  ...8101")
    other_side = t(1, 1, 24362, "ODP TRANSFER FROM SAVINGS ...8102")
    assert match_transfers([odp, other_side], ACCTS) == [
        NewLink(odp.id, other_side.id, None, "amount_date", None)
    ]


def test_fallback_needs_counterpart_in_named_account_within_3_days() -> None:
    odp = t(2, 0, -24362, "ODP TRANSFER TO CHECKING  ...8101")
    wrong_acct = t(5, 0, 24362, "Online Transfer from SAV ...8102")
    too_late = t(1, 4, 24362, "ODP TRANSFER FROM SAVINGS ...8102")
    assert match_transfers([odp, wrong_acct, too_late], ACCTS) == []


def test_external_one_sided_both_directions() -> None:
    out_ = xfer(1, 0, -3000, "8106", "444")
    in_ = xfer(1, 2, 2000, "8106", "555")
    assert match_transfers([out_, in_], ACCTS) == [
        NewLink(out_.id, None, 4, "external", "444"),
        NewLink(None, in_.id, 4, "external", "555"),
    ]


def test_zelle_and_purchases_are_not_transfer_like() -> None:
    kinds = {a.id: a.kind for a in ACCTS}
    zelle = t(1, 0, -5000, "Zelle payment to Pat JPM99", "QUICKPAY_DEBIT")
    sale = t(3, 0, -5000, "WL *STEAM PURCHASE", "Sale")
    card_pay = t(3, 0, 5000, "AUTOMATIC PAYMENT - THANK", "Payment")
    bank_pay = t(1, 0, 5000, "Payment received", "Payment")  # Payment type on a bank acct
    assert not is_transfer_like(zelle, kinds[1])
    assert not is_transfer_like(sale, kinds[3])
    assert is_transfer_like(card_pay, kinds[3])
    assert not is_transfer_like(bank_pay, kinds[1])


def test_skips_pending_linked_manual_and_not_transfer() -> None:
    for flag in ("pending", "linked", "manual", "not_transfer"):
        out_ = xfer(1, 0, -5000, "8102", "111", "SAV")
        in_ = MatchTxn(**{**xfer(2, 0, 5000, "8101", "111").__dict__, flag: True})
        assert match_transfers([out_, in_], ACCTS) == [], flag


def test_unknown_counterparty_is_left_unpaired() -> None:
    lone = xfer(5, 0, -5000, "9999", "777")
    assert match_transfers([lone], ACCTS) == []


def test_card_autopay_ach_links_to_card_payment() -> None:
    # Real data: 8101 "CHASE CREDIT CRD AUTOPAY PPD ID: N" (ACH_DEBIT) <-> card "AUTOMATIC PAYMENT".
    kinds = {a.id: a.kind for a in ACCTS}
    autopay = t(
        1, 0, -20000, "CHASE CREDIT CRD AUTOPAY                    PPD ID: 0000000042", "ACH_DEBIT"
    )
    card = t(3, 1, 20000, "AUTOMATIC PAYMENT - THANK", "Payment")
    decoy = t(1, 0, -20000, "DEPT EDUCATION   STUDENT LN", "ACH_DEBIT")
    assert is_transfer_like(autopay, kinds[1])
    assert not is_transfer_like(decoy, kinds[1])
    assert match_transfers([decoy, autopay, card], ACCTS) == [
        NewLink(autopay.id, card.id, None, "amount_date", None)
    ]


TWO_CARDS = [*ACCTS, AccountInfo(6, "9999", "credit")]


def test_autopay_matching_two_cards_is_left_for_review() -> None:
    # BUG-0003: with two cards both showing a same-amount payment, nearest-date guessing
    # could book the payment against the wrong card.
    autopay = t(1, 0, -20000, "CHASE CREDIT CRD AUTOPAY PPD ID: 1", "ACH_DEBIT")
    a = t(3, 1, 20000, "AUTOMATIC PAYMENT - THANK", "Payment")
    b = t(6, 2, 20000, "AUTOMATIC PAYMENT - THANK", "Payment")
    assert match_transfers([autopay, a, b], TWO_CARDS) == []


def test_autopay_naming_a_card_prefers_it() -> None:
    autopay = t(1, 0, -20000, "CHASE CREDIT CRD AUTOPAY card ending in 9999 PPD ID: 1", "ACH_DEBIT")
    a = t(3, 0, 20000, "AUTOMATIC PAYMENT - THANK", "Payment")
    b = t(6, 2, 20000, "AUTOMATIC PAYMENT - THANK", "Payment")
    assert match_transfers([autopay, a, b], TWO_CARDS) == [
        NewLink(autopay.id, b.id, None, "amount_date", None)
    ]


def test_a_rejected_pair_never_matches() -> None:
    a = xfer(1, 0, -5000, "8102", "77", "SAV")
    b = xfer(2, 0, 5000, "8101", "77")
    assert match_transfers([a, b], ACCTS, rejected={frozenset((a.id, b.id))}) == []


# --- loan tier (FEAT-0018) --------------------------------------------------------------

KEY = "EXAMPLE CU TRANSFER"
SEP = date(2026, 9, 1)
LOAN_ACCTS = [
    *ACCTS,
    AccountInfo(6, None, "liability", match_key=KEY),
    AccountInfo(7, None, "liability", match_key="DEPT EDUCATION"),
]


def chk_pay(day: int, cents: int = -30000, acct: int = 1, **kw: bool) -> MatchTxn:
    """A checking-side loan payment: an ordinary ACH_DEBIT, not transfer-like."""
    return MatchTxn(
        id=next(_ids),
        account_id=acct,
        posted_date=SEP + timedelta(days=day - 1),
        amount_cents=cents,
        description=f"EXAMPLE CU TRANSFER 09{day:02d}",
        bank_type="ACH_DEBIT",
        normalized_key=f"{KEY} 09{day:02d}",
        **kw,
    )


def loan_row(day: int, cents: int = 30000, acct: int = 6, **kw: bool) -> MatchTxn:
    """The loan's own payment row (Example CU importer: positive, bank_type PAYMENT)."""
    return MatchTxn(
        id=next(_ids),
        account_id=acct,
        posted_date=SEP + timedelta(days=day - 1),
        amount_cents=cents,
        description="Online banking Payment - Example CU Online Transfer",
        bank_type="PAYMENT",
        normalized_key="ONLINE BANKING PAYMENT",
        **kw,
    )


def test_loan_payment_row_is_not_transfer_like() -> None:
    # Chase card rows use "Payment"; the loan importer's "PAYMENT" must not count.
    row = loan_row(1)
    assert not is_transfer_like(row, "liability")
    assert not is_transfer_like(row, "credit")
    assert match_transfers([row], LOAN_ACCTS) == []


def test_loan_targets_prefix_money_out_only() -> None:
    assert loan_targets(chk_pay(3), LOAN_ACCTS) == [6]
    assert loan_targets(chk_pay(3, cents=30000), LOAN_ACCTS) == []  # money in
    assert loan_targets(chk_pay(3, acct=6), LOAN_ACCTS) == []  # on the liability itself


def test_loan_tier_one_sided_without_loan_data() -> None:
    pay = chk_pay(3)
    assert match_transfers([pay], LOAN_ACCTS) == [NewLink(pay.id, None, 6, "loan", None)]


def test_loan_tier_pairs_with_loan_row_within_5_days() -> None:
    pay, row, other = chk_pay(3), loan_row(1), loan_row(8)  # 2 days vs 5 days away
    assert match_transfers([other, pay, row], LOAN_ACCTS) == [
        NewLink(pay.id, row.id, None, "loan", None)
    ]


def test_loan_tier_outside_window_stays_one_sided() -> None:
    pay, row = chk_pay(7), loan_row(1)  # 6 days
    assert match_transfers([pay, row], LOAN_ACCTS) == [NewLink(pay.id, None, 6, "loan", None)]


def test_loan_tier_ambiguous_key_no_link() -> None:
    accts = [*LOAN_ACCTS, AccountInfo(8, None, "liability", match_key="EXAMPLE CU")]
    pay = chk_pay(3)
    assert loan_targets(pay, accts) == [6, 8]
    assert match_transfers([pay, loan_row(3)], accts) == []


def test_loan_tier_skips_rejected_and_manual() -> None:
    pay = chk_pay(3)
    assert match_transfers([pay], LOAN_ACCTS, rejected_external={(pay.id, 6)}) == []
    for flag in ("pending", "linked", "manual", "not_transfer"):
        assert match_transfers([chk_pay(3, **{flag: True})], LOAN_ACCTS) == [], flag
    # A rejected pair falls back to the one-sided link; a manual loan row isn't used.
    pay, row = chk_pay(3), loan_row(3)
    assert match_transfers([pay, row], LOAN_ACCTS, rejected={frozenset((pay.id, row.id))}) == [
        NewLink(pay.id, None, 6, "loan", None)
    ]
    pay, row = chk_pay(3), loan_row(3, manual=True)
    assert match_transfers([pay, row], LOAN_ACCTS) == [NewLink(pay.id, None, 6, "loan", None)]


def test_loan_tier_archived_liability_ignored() -> None:
    accts = [*ACCTS, AccountInfo(6, None, "liability", match_key=KEY, archived=True)]
    assert match_transfers([chk_pay(3), loan_row(3)], accts) == []


def test_loan_tier_each_loan_row_used_once() -> None:
    a, b, row = chk_pay(2), chk_pay(3), loan_row(3)
    assert match_transfers([a, b, row], LOAN_ACCTS) == [
        NewLink(a.id, row.id, None, "loan", None),
        NewLink(b.id, None, 6, "loan", None),
    ]


def test_upgrade_one_sided_to_pair() -> None:
    near, far = chk_pay(3, linked=True), chk_pay(14, linked=True)
    row, late, used = loan_row(1), loan_row(20), loan_row(15, linked=True)
    links = [OneSidedLoan(10, near, 6), OneSidedLoan(11, far, 6)]
    # far's only candidate within 5 days is already linked; late is 6 days away.
    assert upgrade_loan_links(links, [row, late, used], rejected=frozenset()) == [(10, row.id)]
    assert upgrade_loan_links(links, [row], rejected={frozenset((near.id, row.id))}) == []
    # Nearest first; each loan row used once.
    a, b, r = chk_pay(2, linked=True), chk_pay(3, linked=True), loan_row(3)
    got = upgrade_loan_links([OneSidedLoan(1, a, 6), OneSidedLoan(2, b, 6)], [r], frozenset())
    assert got == [(2, r.id)]
