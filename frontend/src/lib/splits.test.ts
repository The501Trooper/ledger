import { describe, expect, it } from "vitest";
import { remaining, splitSummary, toParts } from "./splits";

const row = (amount: string, category_id: number | null = null, note = "") => ({ amount, category_id, note });

describe("split parts (FEAT-0007)", () => {
  it("signs parts like the charge and checks they add up", () => {
    expect(toParts(-18000, [row("120", 1, "food"), row("60", 2)])).toEqual({
      parts: [{ amount_cents: -12000, category_id: 1, note: "food" }, { amount_cents: -6000, category_id: 2, note: "" }],
      error: null,
    });
    expect(toParts(5000, [row("30"), row("20")]).parts?.map((p) => p.amount_cents)).toEqual([3000, 2000]); // a refund
  });
  it("explains what's wrong", () => {
    expect(toParts(-18000, [row("180")]).error).toBe("Add at least two parts");
    expect(toParts(-18000, [row("100"), row("60")]).error).toBe("20.00 left to allocate");
    expect(toParts(-18000, [row("120"), row("80")]).error).toBe("20.00 over the charge");
    expect(toParts(-18000, [row("abc"), row("60")]).error).toBe("Every part needs an amount like 12.34");
    expect(toParts(-18000, [row("180"), row("0")]).error).toBe("Every part needs an amount like 12.34");
  });
  it("shows what is left as you type", () => {
    expect(remaining(-18000, [row("120"), row("")])).toBe(-6000); // in the charge's sign
  });
  it("summarises a split for the Grid", () => {
    expect(splitSummary([{ amount_cents: -12000, category_id: 1, note: "" }, { amount_cents: -6000, category_id: null, note: "bags" }], (id) => (id === 1 ? "Groceries" : "?")))
      .toEqual({ text: "Split · 2 categories", title: "−120.00 Groceries\n−60.00 Uncategorized · bags" });
  });
});
