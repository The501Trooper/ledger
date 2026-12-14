import { describe, expect, it } from "vitest";
import type { RuleSuggestion } from "../api/client";
import { acceptBody, acceptedText, draftFromSuggestion, matchText, setsText } from "./suggestions";

const s: RuleSuggestion = {
  match_field: "normalized_key", match_op: "starts_with", match_value: "BLUE DOOR",
  payee_id: null, payee_name: "Blue Door", category_id: 7, source: "prefix", reason: "3 rows",
  count: 3, sum_cents: -3600, keys: ["BLUE DOOR A"], reviewed_different: 0,
};
const payee = (id: number) => ({ 1: "Amazon" } as Record<number, string>)[id];
const cat = (id: number) => ({ 7: "Food › Dining" } as Record<number, string>)[id];

describe("rule suggestions (FEAT-0010)", () => {
  it("describes the match and what it sets, marking a new payee", () => {
    expect(matchText(s)).toBe("starts with BLUE DOOR");
    expect(matchText({ ...s, match_op: "equals" })).toBe("is BLUE DOOR");
    expect(setsText(s, payee, cat)).toBe("Blue Door (new) · Food › Dining");
    expect(setsText({ ...s, payee_id: 1 }, payee, cat)).toBe("Amazon · Food › Dining");
    expect(setsText({ ...s, payee_name: null, category_id: null }, payee, cat)).toBe("");
  });

  it("sends a new payee's name only when there is no payee id", () => {
    expect(acceptBody(s)).toMatchObject({ payee_id: null, payee_name: "Blue Door", category_id: 7 });
    expect(acceptBody({ ...s, payee_id: 1 }).payee_name).toBeNull();
  });

  it("prefills the rule editor", () => {
    const d = draftFromSuggestion(s);
    expect([d.name, d.match_op, d.match_value, d.set_payee_id, d.set_category_id]).toEqual(
      ["Blue Door", "starts_with", "BLUE DOOR", null, 7]);
    expect(draftFromSuggestion({ ...s, payee_id: 1 }, "Amazon").name).toBe("Amazon");
  });

  it("says how many rows the accepted rule labeled", () => {
    expect(acceptedText(s, { rule_id: 1, created_payee_id: 2, changed: 1 })).toBe(
      "Rule created: starts with BLUE DOOR · 1 row labeled");
  });
});
