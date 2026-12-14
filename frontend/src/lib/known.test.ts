import { describe, expect, it } from "vitest";
import type { ReviewGroup } from "../api/client";
import { beforeHistoryText, initiallySkipped, knownDoneText, knownGroups } from "./known";

const group = (key: string, suggestion: ReviewGroup["suggestion"]): ReviewGroup => ({
  key, count: 2, sum_cents: -1000, first_date: "2026-12-01", last_date: "2026-12-05",
  account_ids: [1], transfer_like: false, monthly: [], variants: [], suggestion, rule_suggestion: null,
});

describe("seen-before step (FEAT-0022)", () => {
  const taco = group("TACO BELL", { payee_id: null, category_id: 5, count: 24, consistent: true });
  const amazon = group("AMAZON MKTPL", { payee_id: 2, category_id: null, count: 122, consistent: true });
  const mixed = group("CHECK", { payee_id: 80, category_id: 6, count: 3, consistent: false });
  const fresh = group("NEW PLACE", null);

  it("keeps only merchants labelled one way before", () => {
    expect(knownGroups([taco, amazon, mixed, fresh]).map((g) => g.key)).toEqual(["TACO BELL", "AMAZON MKTPL"]);
  });

  it("leaves a label without a category unticked", () => {
    expect([...initiallySkipped([taco, amazon])]).toEqual(["AMAZON MKTPL"]);
  });

  it("describes what was done and why transfers can't pair", () => {
    expect(knownDoneText(48, 97)).toBe("Labeled 97 rows and added 48 rules for merchants seen before");
    expect(knownDoneText(1, 1)).toBe("Labeled 1 row and added 1 rule for merchants seen before");
    expect(beforeHistoryText([{ account_id: 1, first_date: "2025-01-06", count: 12 }], () => "CHK ··8101"))
      .toBe("12 name CHK ··8101 but are dated before its history starts (2025-01-06)");
  });
});
