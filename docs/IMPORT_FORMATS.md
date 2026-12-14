# Import formats

Ledger imports Chase "Activity" CSV exports. The parsers live in `backend/ledger/importers/`.
They are pure: text in, `RawTxn` rows out. Real exports never go into git. The synthetic
fixtures in `backend/tests/fixtures/` copy the layouts and quirks below.

## Files

- **Filename:** `Chase<last4>_Activity_<YYYYMMDD>.csv` (case-insensitive; browser suffixes
  like ` (1)` are fine). `<last4>` maps the file to an account. If a file has been renamed,
  the preview shows no account and the user must choose one before committing.
- **Decoding:** UTF-8 (a BOM is stripped). If that fails, cp1252 (Excel re-saves).
- **Line endings:** CRLF in real exports. LF also works.
- **Dates:** `MM/DD/YYYY`. Zero padding is optional (`3/5/2026` works).
- **Amounts:** signed decimals. `$` and thousands separators are tolerated
  (`"-$1,234.56"`). Stored as integer cents.
- **Detection:** by content, not by filename. A CSV is matched by its header row; a saved
  HTML page is matched by its text (`Transaction History` and `<tr class="rows">`). Anything
  else (an unknown header, a PDF) shows "Unrecognized file format" in the preview.

## Bank layout (checking, savings): parser `chase_bank`

Header: `Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #`.
Every data row has a trailing empty 8th field.

| column | notes |
|---|---|
| Details | `DEBIT`, `CREDIT`, `CHECK`, `DSLIP` |
| Posting Date | `posted_date` |
| Description | stored verbatim as `raw_description` |
| Amount | signed; negative = money out |
| Type | `DEBIT_CARD`, `ACCT_XFER`, `ACH_DEBIT`, `ACH_CREDIT`, `CHECK_PAID`, `MISC_DEBIT`, `MISC_CREDIT`, `PARTNERFI_TO_CHASE`, `CHASE_TO_PARTNERFI`, `QUICKPAY_CREDIT`, `LOAN_PMT`, `CHECK_DEPOSIT`, `DEPOSIT`, `ATM`, `FEE_TRANSACTION`, … Unknown values are accepted and stored as-is |
| Balance | running balance after the row. **Blank (`" "`) means pending** |
| Check or Slip # | `check_no` |

- Rows are newest first. `row_index` 0 is the newest row.
- **There is no transaction ID.** Identical (date, description, amount) rows legitimately
  occur. Dedupe is by occurrence count (ADR 0002).
- **Online transfers** carry `transaction#: <n>` in the description, and both sides share
  the same number. The counterparty appears as `CHK ...NNNN` / `SAV ...NNNN`
  (e.g. `Online Transfer to  SAV ...9002 transaction#: 11112222333 03/02`).
- **Card payments** are `Type=LOAN_PMT` with `Payment to Chase card ending in NNNN MM/DD`.
  They carry no shared ID; the card side is a `Payment` row a few days apart.
- **Card autopay** shows on checking as `ACH_DEBIT` `CHASE CREDIT CRD AUTOPAY  PPD ID: …`
  (names no card). The card side is `AUTOMATIC PAYMENT - THANK` (`Payment`) 1–4 days later.
- **Zelle**: `Zelle payment to/from <name> <ref>` (types `QUICKPAY_*`, `PARTNERFI_TO_CHASE`,
  `CHASE_TO_PARTNERFI`). These are income or expense, **not** transfers.

## Card layout (credit card): parser `chase_card`

Header: `Transaction Date,Post Date,Description,Category,Type,Amount,Memo`.

| column | notes |
|---|---|
| Transaction Date | `txn_date` |
| Post Date | `posted_date` |
| Description | `raw_description` |
| Category | Chase's own category, stored as `bank_category` (a hint only; blank for payments) |
| Type | `Sale`, `Payment`, `Fee`, `Return`, `Adjustment` |
| Amount | negative for purchases and fees, positive for payments and returns |
| Memo | ignored (blank in every observed export) |

There is no balance column and no pending rows. Every card row is posted.

## Loan layout: parser `html_loan`

a credit union's online banking **Print Transactions** page (Date Range: All Dates) saved as
`.htm`. Its CSV export covers only two years, so the page is the source. The parser reads
the `<tr class="rows">` rows with stdlib `html.parser` and ignores scripts, tokens and
the header block. Import it into a `liability` account (no last 4 needed).

| cell | notes |
|---|---|
| `td.trancdate` | `MM/DD/YY` (20YY), surrounded by whitespace |
| `td.specdesp` | `raw_description`, whitespace collapsed |
| `td.deb`, `td.cred` | `amount_cents = -(credit - debit)`: a payment is positive, the opening "New loan" row negative |
| `td.bal` | `balance_cents = -balance` (negative when owed) |

- Rows are oldest first in the file; `row_index` is 0 for the newest, as elsewhere.
- A payment description reads `... GROSS AMT: $-300.00 PRINCIPAL: $-250.00 INTEREST:
  $50.00 - <source>`. Principal-only rows omit `INTEREST`. Such a row gets `bank_type`
  `PAYMENT` and a `transaction_loan_parts` row (`principal_cents`, `interest_cents`, 0
  when absent). The parser rejects the file (`ParseError`) if principal + interest or the
  gross differs from the amount.
- The source suffix is `OLDCU OLB XFR` before May 2025 and `Example CU Online Transfer`
  after; both are kept verbatim.
- The balance moves by the principal, not the amount, so continuity warnings are not
  computed for this parser.
- Re-importing a longer print adds only the newer rows (and their parts).

## Adding a new format

1. Implement the `Parser` protocol (`name`, `default_kind`, `detect(header)`,
   `parse(text) -> list[RawTxn]`) in a new module in `ledger/importers/`. Raise
   `ParseError(line, message)` for bad rows.
2. Add an instance to `PARSERS` in `ledger/importers/registry.py` (a non-CSV format
   implements `detect_text(text)` and goes in `TEXT_PARSERS` instead).
3. Add a synthetic fixture to `backend/tests/fixtures/` and tests to
   `backend/tests/test_importers.py`.
4. Document the layout here.
