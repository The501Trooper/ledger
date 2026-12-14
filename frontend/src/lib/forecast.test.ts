import { describe, expect, it } from "vitest";
import { project } from "./forecast";

const e = (key: string, date: string, amount: number, min = amount, max = amount) =>
  ({ key, date, amount_cents: amount, min_cents: min, max_cents: max });
const base = { start_date: "2026-10-30", start_balance_cents: 100000, days: 5, daily_spend_cents: -1000 };

describe("project (FEAT-0009)", () => {
  it("walks day by day across a month end, adding the band and each day's entries", () => {
    const r = project({ ...base, entries: [e("a", "2026-11-01", -50000), e("b", "2026-11-03", 20000)] }, new Set(), true);
    expect(r.points.map((p) => [p.date, p.balance_cents])).toEqual([
      ["2026-10-30", 100000], ["2026-10-31", 99000], ["2026-11-01", 48000],
      ["2026-11-02", 47000], ["2026-11-03", 66000], ["2026-11-04", 65000],
    ]);
    expect(r.lowest).toEqual({ date: "2026-11-02", balance_cents: 47000 });
  });

  it("switching an entry off moves every later point", () => {
    const r = project({ ...base, entries: [e("a", "2026-11-01", -50000)] }, new Set(["a"]), false);
    expect(r.points.at(-1)?.balance_cents).toBe(100000);
  });

  it("the everyday band moves the typical line only (BUG-0017)", () => {
    const r = project({ ...base, entries: [e("gas", "2026-11-01", -9500, -14000, -6000)] }, new Set(), true);
    const last = r.points.at(-1)!;
    expect([last.low_cents, last.balance_cents, last.high_cents]).toEqual([86000, 85500, 94000]);
  });

  it("ranges give a low and a high line; the worst case is the low line's minimum", () => {
    const r = project({ ...base, entries: [e("gas", "2026-11-01", -9500, -14000, -6000), e("pay", "2026-11-02", 200000)] }, new Set(), false);
    const nov1 = r.points.find((p) => p.date === "2026-11-01")!;
    expect([nov1.low_cents, nov1.balance_cents, nov1.high_cents]).toEqual([86000, 90500, 94000]);
    expect(r.worst).toEqual({ date: "2026-11-01", balance_cents: 86000 });
  });

  it("takes the first of equal minima, and works with no entries", () => {
    const r = project({ ...base, daily_spend_cents: 0, entries: [] }, new Set(), true);
    expect(r.lowest).toEqual({ date: "2026-10-30", balance_cents: 100000 });
    expect(r.points).toHaveLength(6);
  });
});
