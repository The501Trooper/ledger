import { describe, expect, it } from "vitest";
import { enterPicks, reconcileSelection } from "./selection";

describe("reconcileSelection", () => {
  it("drops selected rows that are no longer shown (review finding #4)", () => {
    const sel = new Set([1, 2, 3]);
    expect([...reconcileSelection(sel, [{ id: 2 }, { id: 9 }])]).toEqual([2]);
  });
  it("returns the same set when nothing changed", () => {
    const sel = new Set([2]);
    expect(reconcileSelection(sel, [{ id: 2 }])).toBe(sel);
  });
});

describe("enterPicks (combobox)", () => {
  it("does not pick when nothing was typed, so ↵ keeps the current value (finding #8)", () => {
    expect(enterPicks("", 0)).toBe(false);
    expect(enterPicks("   ", 0)).toBe(false);
  });
  it("picks the highlighted option once the owner typed or moved", () => {
    expect(enterPicks("gro", 0)).toBe(true);
    expect(enterPicks("", 0, true)).toBe(true);
  });
});
