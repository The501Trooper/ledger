import { describe, expect, it } from "vitest";
import { T } from "./chartTheme";
import { balanceOption } from "./charts";
import { monthEndValues, valueAt } from "./balances";

const pts = [
  { date: "2026-01-15", balance_cents: 1000 },
  { date: "2026-02-03", balance_cents: 2500 },
  { date: "2026-03-31", balance_cents: -400 },
];

describe("valueAt", () => {
  it("carries the last value on or before the date", () => {
    expect(valueAt(pts, "2026-02-03")).toBe(2500);
    expect(valueAt(pts, "2026-03-30")).toBe(2500);
    expect(valueAt(pts, "2027-01-01")).toBe(-400);
  });
  it("is null before the first point", () => {
    expect(valueAt(pts, "2026-01-14")).toBeNull();
  });
});

describe("monthEndValues", () => {
  it("samples each month's end, the last month at its last point", () => {
    expect(monthEndValues(pts)).toEqual([10, 25, -4]);
    expect(monthEndValues([])).toEqual([]);
  });
});

describe("balanceOption", () => {
  it("draws end-of-day step lines in dollars on a time axis", () => {
    const opt = balanceOption([{ name: "CHK ··0001", points: pts }], T.dark) as {
      xAxis: { type: string };
      series: { name: string; step: string; data: [string, number][]; areaStyle?: unknown }[];
    };
    expect(opt.xAxis.type).toBe("time");
    expect(opt.series[0].step).toBe("end");
    expect(opt.series[0].data[2]).toEqual(["2026-03-31", -4]);
    expect(opt.series[0].areaStyle).toBeUndefined();
  });
  it("fills the area for the net-worth chart", () => {
    const opt = balanceOption([{ name: "Net worth", points: pts }], T.dark, { area: true }) as {
      series: { areaStyle?: unknown }[];
    };
    expect(opt.series[0].areaStyle).toBeTruthy();
  });
});

describe("balanceOption (BUG-0006)", () => {
  it("shows a symbol for a one-point line and keeps colours by position in the full list", () => {
    const one = balanceOption([{ name: "A", points: [{ date: "2026-10-01", balance_cents: 100 }] }], T.dark) as {
      series: { showSymbol: boolean }[];
    };
    expect(one.series[0].showSymbol).toBe(true);
    const iso = balanceOption([{ name: "C", points: pts, colorIndex: 2 }], T.dark) as { series: { color: string }[] };
    expect(iso.series[0].color).toBe(T.dark.chart[2]);
  });
});
