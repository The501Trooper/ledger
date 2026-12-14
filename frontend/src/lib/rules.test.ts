import { describe, expect, it } from "vitest";
import { describeRule, draftFromRule, emptyDraft, ruleBody, transferDraft } from "./rules";

describe("ruleBody", () => {
  it("converts dollar bounds to cents and blanks to null", () => {
    const d = { ...emptyDraft(), match_value: "KING", amount_min: "−50", amount_max: "-1.5", bank_type: " " };
    expect(ruleBody(d)).toEqual({
      ok: true,
      body: {
        match_field: "normalized_key",
        match_op: "starts_with",
        match_value: "KING",
        account_id: null,
        bank_type: null,
        amount_min_cents: -5000,
        amount_max_cents: -150,
        transfer_from_account_id: null,
        transfer_to_account_id: null,
        set_payee_id: null,
        set_category_id: null,
        add_tag_ids: [],
      },
    });
  });

  it("reports a bad amount", () => {
    expect(ruleBody({ ...emptyDraft(), amount_min: "12.345" })).toEqual({
      ok: false,
      error: "Amount min is not a valid amount",
    });
  });
});

describe("draftFromRule", () => {
  it("round-trips a stored rule into editable text fields", () => {
    const d = draftFromRule({
      id: 3, name: "Fuel", priority: 2, enabled: true, last_applied_at: null,
      match_field: "raw_description", match_op: "contains", match_value: "FUEL",
      account_id: 1, bank_type: "DEBIT_CARD", amount_min_cents: -10000, amount_max_cents: null,
      set_payee_id: null, set_category_id: 7, add_tag_ids: [2],
    });
    expect(d).toMatchObject({ name: "Fuel", amount_min: "-100.00", amount_max: "", bank_type: "DEBIT_CARD", add_tag_ids: [2] });
  });
});

describe("describeRule", () => {
  it("summarises the match like the Rules list (DESIGN.md §8)", () => {
    expect(describeRule({ ...emptyDraft(), match_value: "GROCERY MART #" })).toBe('merchant starts with "GROCERY MART #"');
    expect(describeRule({ ...emptyDraft(), match_field: "raw_description", match_op: "regex", match_value: "^A" })).toBe('description matches /^A/');
    expect(describeRule({ ...emptyDraft(), match_value: "" })).toBe("any transaction");
  });
});

describe("moveId (rules drag reorder)", async () => {
  const { moveId } = await import("./rules");
  it("moves an id to the target's position, either direction", () => {
    expect(moveId([1, 2, 3, 4], 4, 2)).toEqual([1, 4, 2, 3]); // dropped on 2: lands above it
    expect(moveId([1, 2, 3, 4], 1, 3)).toEqual([2, 3, 1, 4]); // dragged down onto 3: lands on its place
    expect(moveId([1, 2, 3], 2, 2)).toEqual([1, 2, 3]);
  });
});

describe("transfer rules (FEAT-0023)", () => {
  const name = (id: number) => ({ 1: "Checking", 2: "Pat - Checking" } as Record<number, string>)[id] ?? `#${id}`;

  it("describes the accounts and prefills one repeating transfer", () => {
    expect(describeRule({ transfer_from_account_id: 1, transfer_to_account_id: 2 }, name))
      .toBe("transfer Checking → Pat - Checking");
    expect(describeRule({ transfer_to_account_id: 2, match_value: "ZELLE" }, name))
      .toBe('transfer any account → Pat - Checking · merchant starts with "ZELLE"');
    const d = transferDraft({ from_account_id: 1, to_account_id: 2, amount_cents: 10000 }, name);
    expect(d).toMatchObject({
      name: "Checking → Pat - Checking $100.00", match_value: "", amount_min: "100.00", amount_max: "100.00",
      transfer_from_account_id: 1, transfer_to_account_id: 2,
    });
    const built = ruleBody(d);
    expect(built.ok && built.body).toMatchObject({
      transfer_from_account_id: 1, transfer_to_account_id: 2, amount_min_cents: 10000, amount_max_cents: 10000,
    });
  });
});
