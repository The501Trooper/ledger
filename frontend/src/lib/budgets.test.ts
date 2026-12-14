import { describe, expect, it } from "vitest";
import { budgetBar, monthShift, paceFor } from "./budgets";

describe("budgetBar (DESIGN.md §5)", () => {
  it("fills to the share spent, with the pace tick on the budget scale", () => {
    expect(budgetBar(5000, 10000, 0.3)).toEqual({
      pct: 50, state: "under", solid: 50, hatch: 0, marker: null, tick: 30, leftCents: 5000,
    });
  });
  it("warns from 85% up to 100%", () => {
    expect(budgetBar(8500, 10000, null).state).toBe("warn");
    expect(budgetBar(10000, 10000, null).state).toBe("warn");
    expect(budgetBar(8499, 10000, null).state).toBe("under");
  });
  it("rescales to the amount spent when over: budget solid, overage hatched, a budget line", () => {
    const b = budgetBar(12500, 10000, 0.5);
    expect(b).toMatchObject({ pct: 125, state: "over", solid: 80, hatch: 20, marker: 80, leftCents: -2500 });
    expect(b.tick).toBeCloseTo(40);
  });
  it("handles a zero budget and net refunds", () => {
    expect(budgetBar(100, 0, null)).toMatchObject({ pct: null, state: "over", solid: 0, hatch: 100, marker: 0 });
    expect(budgetBar(0, 0, null)).toMatchObject({ pct: null, state: "under", solid: 0, hatch: 0 });
    expect(budgetBar(-500, 1000, null)).toMatchObject({ pct: -50, state: "under", solid: 0, leftCents: 1500 });
  });
});

describe("months", () => {
  it("shifts across year boundaries", () => {
    expect(monthShift("2026-01", -1)).toBe("2025-12");
    expect(monthShift("2025-12", 1)).toBe("2026-01");
    expect(monthShift("2026-03", -14)).toBe("2025-01");
  });
  it("has a pace only for the current month", () => {
    const today = new Date(2026, 9, 9);
    expect(paceFor("2026-10", today)).toBeCloseTo(9 / 31);
    expect(paceFor("2026-09", today)).toBeNull();
  });
});
