import { describe, expect, it } from "vitest";
import { displayText, rankOptions, splitByRanges, type Option } from "./fuzzy";

const opts: Option[] = [
  { id: 1, label: "Groceries", group: "Food", usage: 3 },
  { id: 2, label: "Dining", group: "Food", usage: 40 },
  { id: 3, label: "Gas", group: "Transport", usage: 9 },
  { id: 4, label: "Gifts & Donations", group: "Gifts & Donations", usage: 0 },
  { id: 5, label: "Fees", group: "Fees", usage: 12 },
  { id: 6, label: "Other income", group: "Income", usage: 1 },
];

describe("displayText", () => {
  it("joins group and name, collapsing same-named groups", () => {
    expect(displayText(opts[0])).toBe("Food › Groceries");
    expect(displayText(opts[3])).toBe("Gifts & Donations");
    expect(displayText({ id: 9, label: "Payee" })).toBe("Payee");
  });
});

describe("rankOptions (DESIGN.md §5 combobox)", () => {
  it("lists everything by usage when the query is empty", () => {
    expect(rankOptions("", opts).map((r) => r.option.id)).toEqual([2, 5, 3, 1, 6, 4]);
  });

  it("ranks full prefix above word prefix above infix, then usage", () => {
    // "fo": prefix of "Food › ..." (1, 2); infix nowhere else
    expect(rankOptions("fo", opts).map((r) => r.option.id)).toEqual([2, 1]);
    // "g": prefix of "Gas"? no — display is "Transport › Gas", word prefix.
    // "Gifts..." is a full prefix; Groceries and Gas are word prefixes (by usage).
    expect(rankOptions("g", opts).map((r) => r.option.id)).toEqual([4, 3, 1]);
    // "in": word prefix of "Income › Other income"; infix of "Dining"
    expect(rankOptions("in", opts).map((r) => r.option.id)).toEqual([6, 2]);
  });

  it("is case-insensitive and reports the matched range", () => {
    const [top] = rankOptions("GROC", opts);
    expect(top.option.id).toBe(1);
    expect(top.ranges).toEqual([[7, 11]]);
  });

  it("matches multiple words in order, each as a word prefix", () => {
    const r = rankOptions("fo gr", opts);
    expect(r.map((x) => x.option.id)).toEqual([1]);
    expect(r[0].ranges).toEqual([
      [0, 2],
      [7, 9],
    ]);
  });

  it("drops non-matches and honours the limit", () => {
    expect(rankOptions("zzz", opts)).toEqual([]);
    expect(rankOptions("", opts, 2)).toHaveLength(2);
  });
});

describe("splitByRanges", () => {
  it("splits text into plain and bold parts", () => {
    expect(splitByRanges("Food › Groceries", [[7, 11]])).toEqual([
      { text: "Food › ", bold: false },
      { text: "Groc", bold: true },
      { text: "eries", bold: false },
    ]);
  });
});
