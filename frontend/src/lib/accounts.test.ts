import { describe, expect, it } from "vitest";
import type { Account } from "../api/client";
import { accountLabel, accountOption, accountTitle, getAccountLabelMode, setAccountLabelMode } from "./accounts";

const acct = (kind: Account["kind"], last4: string | null, name = "x"): Account => ({
  id: 1, last4, name, kind, is_tracked: kind !== "external",
  opening_balance_cents: 0, opening_balance_date: null, archived: false,
  subtype: null, original_amount_cents: null, opened_on: null, interest_rate_bps: null, payment_match_key: null,
});

describe("accountLabel (DESIGN.md §3)", () => {
  it("number: abbreviates kind and shows the last 4", () => {
    expect(accountLabel(acct("checking", "8101"), "number")).toBe("CHK ··8101");
    expect(accountLabel(acct("savings", "8102"), "number")).toBe("SAV ··8102");
    expect(accountLabel(acct("credit", "8103"), "number")).toBe("CC ··8103");
    expect(accountLabel(acct("external", "8106"), "number")).toBe("↗ ··8106");
    expect(accountLabel(undefined)).toBe("?");
  });

  it("name and both: the name you gave the account", () => {
    const a = acct("checking", "8104", "Pat - Checking");
    expect(accountLabel(a, "name")).toBe("Pat - Checking");
    expect(accountLabel(a, "both")).toBe("Pat - Checking ··8104");
    // no name known (e.g. a row that only carries kind and last 4): the number
    expect(accountLabel({ kind: "checking", last4: "8104" }, "name")).toBe("CHK ··8104");
  });

  it("follows the shared setting, Name by default", () => {
    const a = acct("checking", "8101", "Checking");
    expect(getAccountLabelMode()).toBe("name");
    expect(accountLabel(a)).toBe("Checking");
    setAccountLabelMode("number");
    expect(accountLabel(a)).toBe("CHK ··8101");
    setAccountLabelMode("name");
  });

  it("pickers and hover titles always carry both", () => {
    const a = acct("credit", "8103", "Credit Card");
    expect(accountOption(a)).toBe("Credit Card ··8103");
    expect(accountTitle(a)).toBe("Credit Card · CC ··8103");
    expect(accountTitle(undefined)).toBe("");
  });

  it("a null last 4 drops the ··NNNN part (liabilities)", () => {
    const loan = acct("liability", null, "Car loan");
    expect(accountLabel(loan, "number")).toBe("LN");
    expect(accountLabel(loan, "name")).toBe("Car loan");
    expect(accountLabel(loan, "both")).toBe("Car loan");
    expect(accountOption(loan)).toBe("Car loan");
    expect(accountTitle(loan)).toBe("Car loan · LN");
  });
});
