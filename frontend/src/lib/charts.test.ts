import { describe, expect, it } from "vitest";
import { T } from "./chartTheme";
import { cashflowOption, forecastOption, principalInterestOption, groupMonthlyOption, optionKey, stackedTrendOption, treemapOption, trendSeries } from "./charts";

const t = T.dark;

describe("trendSeries (DESIGN.md §6 stacked bar)", () => {
  const points = [
    { month: "2026-01", group: "Food", group_id: 1, amount_cents: -4000 },
    { month: "2026-01", group: "Uncategorized", group_id: null, amount_cents: -950 },
    { month: "2026-02", group: "Shopping", group_id: 2, amount_cents: -9000 },
    { month: "2026-02", group: "Food", group_id: 1, amount_cents: -1000 },
  ];

  it("orders groups by size (largest at the bottom) with Uncategorized always on top", () => {
    const s = trendSeries(points, ["2026-01", "2026-02", "2026-03"]);
    expect(s.map((x) => x.name)).toEqual(["Shopping", "Food", "Uncategorized"]);
  });

  it("fills every month and shows spending as positive dollars", () => {
    const s = trendSeries(points, ["2026-01", "2026-02", "2026-03"]);
    expect(s.find((x) => x.name === "Food")?.values).toEqual([40, 10, 0]);
  });

  it("hatches Uncategorized with the decal", () => {
    const opt = stackedTrendOption(points, ["2026-01", "2026-02"], t, "2026-03") as {
      series: { name: string; itemStyle?: { decal?: unknown } }[];
    };
    expect(opt.series.at(-1)?.name).toBe("Uncategorized");
    expect(opt.series.at(-1)?.itemStyle?.decal).toBeTruthy();
  });
});

describe("cashflowOption", () => {
  it("puts income above zero, spending below, and a net line", () => {
    const opt = cashflowOption(
      [{ month: "2026-01", income_cents: 100000, spending_cents: -4950, net_cents: 95050, savings_rate: 0.95 }],
      t,
      "2026-02",
    ) as { series: { name: string; type: string; data: unknown[] }[] };
    const by = Object.fromEntries(opt.series.map((s) => [s.name, s]));
    expect(by.Income.data[0]).toMatchObject({ value: 1000 });
    expect(by.Spending.data[0]).toMatchObject({ value: -49.5 });
    expect(by.Net.type).toBe("line");
    expect(by.Net.data[0]).toBe(950.5);
  });
});

describe("budgetHistoryOption", () => {
  it("shows actual as bars (over budget in the negative color) and the budget as a step line", async () => {
    const { budgetHistoryOption } = await import("./charts");
    const opt = budgetHistoryOption(
      [
        { month: "2026-01", budget_cents: 6000, spent_cents: 4500 },
        { month: "2026-02", budget_cents: 2000, spent_cents: 3000 },
      ],
      t,
    ) as { series: { name: string; type: string; data: unknown[] }[] };
    const [actual, budget] = opt.series;
    expect(actual.type).toBe("bar");
    expect(actual.data[0]).toMatchObject({ value: 45 });
    expect(actual.data[1]).toMatchObject({ value: 30, itemStyle: { color: t.neg } });
    expect(budget).toMatchObject({ name: "Budget", type: "line", step: "middle" });
    expect(budget.data).toEqual([60, 20]);
  });
});

describe("groupMonthlyOption", () => {
  it("shows each month's size as a bar, coloured by sign", async () => {
    const { groupMonthlyOption } = await import("./charts");
    const opt = groupMonthlyOption(
      [
        { month: "2026-01", cents: -1000, count: 2 },
        { month: "2026-02", cents: 0, count: 0 },
        { month: "2026-03", cents: 2500, count: 1 },
      ],
      t,
    ) as { series: { data: { value: number; itemStyle: { color: string } }[] }[] };
    const d = opt.series[0].data;
    expect(d.map((x) => x.value)).toEqual([10, 0, 25]);
    expect(d[0].itemStyle.color).toBe(t.neg);
    expect(d[2].itemStyle.color).toBe(t.pos);
  });
});


describe("optionKey", () => {
  it("is equal for equal options and differs when data or a formatter changes", () => {
    const a = { series: [{ data: [1, 2] }], tooltip: { formatter: (p: unknown) => String(p) } };
    const b = { series: [{ data: [1, 2] }], tooltip: { formatter: (p: unknown) => String(p) } };
    expect(optionKey(a)).toBe(optionKey(b));
    expect(optionKey({ ...a, series: [{ data: [1, 3] }] })).not.toBe(optionKey(a));
    expect(optionKey({ ...a, tooltip: { formatter: () => "x" } })).not.toBe(optionKey(a));
  });
});


type N = Parameters<typeof treemapOption>[0][number];
const node = (name: string, kind: string, id: number | null, amount_cents: number, children: N[] = []): N =>
  ({ name, kind, id, amount_cents, prev_cents: 0, count: 1, children }) as N;

describe("treemapOption", () => {
  const food = node("Food", "group", 1, -900, [
    node("Groceries", "category", 10, -1000),
    node("Returns", "category", 11, 100), // nets positive: no tile
  ]);
  const tree = [food, node("Uncategorized", "uncategorized", null, -50)];
  const data = (o: ReturnType<typeof treemapOption>) =>
    o.series[0].data as { name: string; value: number; net: number; children?: { name: string; value: number }[] }[];

  it("sizes a group by its spending tiles and labels it with its net", () => {
    const [g] = data(treemapOption(tree, t));
    expect(g.children?.map((c) => [c.name, c.value])).toEqual([["Groceries", 10]]);
    expect(g.value).toBe(10);
    expect(g.net).toBe(-9);
  });

  it("zooms to one group's categories", () => {
    const tiles = data(treemapOption(tree, t, "group:1"));
    expect(tiles.map((c) => c.name)).toEqual(["Groceries"]);
  });
});

describe("trendSeries keys", () => {
  it("keeps two groups with the same name apart", () => {
    const pts = [
      { month: "2026-09", group: "Misc", group_id: 1, amount_cents: -100 },
      { month: "2026-09", group: "Misc", group_id: 2, amount_cents: -200 },
    ];
    expect(trendSeries(pts, ["2026-09"]).map((s) => s.groupId)).toEqual([2, 1]);
  });
});

describe("groupMonthlyOption key", () => {
  it("changes when only the row counts change (the tooltip shows them)", () => {
    const a = groupMonthlyOption([{ month: "2026-09", cents: -500, count: 2 }], t);
    const b = groupMonthlyOption([{ month: "2026-09", cents: -500, count: 3 }], t);
    expect(optionKey(a)).not.toBe(optionKey(b));
  });
});

describe("moved out of a group (FEAT-0016)", () => {
  it("keys the moved-out series apart from Uncategorized", () => {
    const pts = [
      { month: "2026-09", group: "Uncategorized", group_id: null, amount_cents: -100, kind: "uncategorized" },
      { month: "2026-09", group: "Moved out of Joint", group_id: null, amount_cents: -300, kind: "moved_out" },
    ];
    const s = trendSeries(pts, ["2026-09"]);
    expect(s.map((x) => x.key).sort()).toEqual(["moved_out", "uncategorized"]);
  });

  it("draws the moved-out node with its accounts and its own colour", () => {
    const moved = node("Moved out of Joint", "moved_out", null, -500, [
      node("Pat - Checking", "account", 3, -300),
      node("Sam - Checking", "account", 5, -200),
    ]);
    const data = treemapOption([moved], t).series[0].data as { name: string; value: number; itemStyle?: { color?: string }; children?: { name: string }[] }[];
    expect(data[0].children?.map((c) => c.name)).toEqual(["Pat - Checking", "Sam - Checking"]);
    expect(data[0].value).toBe(5);
    expect(data[0].itemStyle?.color).toBe(t.text3);
    const zoomed = treemapOption([moved], t, "moved_out:Moved out of Joint").series[0].data as { name: string }[];
    expect(zoomed.map((c) => c.name)).toEqual(["Pat - Checking", "Sam - Checking"]);
  });
});

describe("forecastOption (FEAT-0009)", () => {
  const pts = Array.from({ length: 61 }, (_, i) => ({
    date: `2026-${String(10 + Math.floor(i / 31)).padStart(2, "0")}-${String((i % 31) + 1).padStart(2, "0")}`,
    balance_cents: 100000 - i * 1000, low_cents: 90000 - i * 1000, high_cents: 110000 - i * 1000,
  }));
  const o = forecastOption(pts, { date: pts[60].date, balance_cents: 40000 }, 50000, t);
  type S = { name?: string; lineStyle?: { type?: string }; stack?: string; data: unknown[]; markLine?: { data: { yAxis: number }[] }; markPoint?: { data: { coord: unknown[] }[] } };
  const series = o.series as S[];
  it("draws the typical line solid for 30 days, then dashed", () => {
    const solid = series.find((x) => x.name === "Expected")!;
    const dashed = series.find((x) => x.name === "Expected (later)")!;
    expect(solid.data).toHaveLength(31);
    expect(dashed.lineStyle?.type).toBe("dashed");
    expect(dashed.data).toHaveLength(31); // overlaps on day 30
  });
  it("shades the best-to-worst band and marks the lowest point and the warning level", () => {
    expect(series.filter((x) => x.stack === "band")).toHaveLength(2);
    const solid = series.find((x) => x.name === "Expected")!;
    expect(solid.markLine?.data[0].yAxis).toBe(500);
    const marked = series.find((x) => x.markPoint)!;
    expect(marked.markPoint?.data[0].coord).toEqual([pts[60].date, 400]);
  });
});

describe("principalInterestOption (FEAT-0018)", () => {
  const pay = (date: string, principal: number | null, interest: number | null) => ({
    date, amount_cents: (principal ?? 0) + (interest ?? 0), txn_id: 1, from_account_id: null, method: null,
    principal_cents: principal, interest_cents: interest,
  });
  it("stacks principal and interest by month, oldest first, skipping unsplit payments", () => {
    const opt = principalInterestOption(
      [pay("2026-03-05", 30000, 4000), pay("2026-02-20", 28000, 6000), pay("2026-02-05", 1000, 500), pay("2026-03-30", null, null)],
      T.dark,
    ) as { xAxis: { data: string[] }; series: { name: string; stack: string; data: number[] }[] };
    expect(opt.xAxis.data).toHaveLength(2);
    expect(opt.series.map((s) => s.name)).toEqual(["Principal", "Interest"]);
    expect(new Set(opt.series.map((s) => s.stack)).size).toBe(1);
    expect(opt.series[0].data).toEqual([290, 300]);
    expect(opt.series[1].data).toEqual([65, 40]);
  });
});
