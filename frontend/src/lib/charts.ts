// ECharts option builders for the analytics pages (DESIGN.md §6). Values are dollars;
// spending is shown as positive bars except in the diverging cash-flow chart.
import type { ThemeTokens } from "./chartTheme";
import { compact, money, uncategorized } from "./chartTheme";
import { monthLabel } from "./range";

const dollars = (c: number) => Math.round(c) / 100;
const axisMoney = (v: number) => compact(v);

export interface TrendPoint {
  month: string;
  group: string;
  group_id?: number | null;
  amount_cents: number;
  kind?: string; // group | uncategorized | moved_out (FEAT-0016)
}

const rank = (key: string) => (key === "uncategorized" ? 2 : key === "moved_out" ? 1 : 0);

export function trendSeries(points: TrendPoint[], months: string[]) {
  const byGroup = new Map<string, { key: string; name: string; groupId: number | null; values: number[]; total: number }>();
  for (const p of points) {
    const i = months.indexOf(p.month);
    if (i < 0) continue;
    // Names may repeat; money moved out of a group has no group id either.
    const key = p.kind === "moved_out" ? "moved_out" : p.group_id == null ? "uncategorized" : `group:${p.group_id}`;
    let g = byGroup.get(key);
    if (!g) {
      g = { key, name: p.group, groupId: p.group_id ?? null, values: months.map(() => 0), total: 0 };
      byGroup.set(key, g);
    }
    g.values[i] = dollars(g.values[i] * 100 - p.amount_cents);
    g.total -= p.amount_cents;
  }
  return [...byGroup.values()].sort(
    // Groups by size, then money moved out, then Uncategorized (on top of the stack).
    (a, b) => rank(a.key) - rank(b.key) || b.total - a.total,
  );
}

/** A month bar for the current, partial month gets the hatch at 45% (DESIGN.md §6). */
function partial(t: ThemeTokens) {
  return { opacity: 0.45, decal: { symbol: "rect", dashArrayX: [1, 0], dashArrayY: [2, 3], rotation: -Math.PI / 4, color: t.text3 } };
}

function tooltipRows(t: ThemeTokens) {
  return {
    trigger: "axis",
    axisPointer: { type: "shadow" },
    valueFormatter: (v: number) => money(v),
    extraCssText: `border-radius:4px;color:${t.text}`,
  };
}

export function stackedTrendOption(points: TrendPoint[], months: string[], t: ThemeTokens, currentMonth: string) {
  const series = trendSeries(points, months);
  return {
    legend: { top: 0, left: 0, data: series.map((s) => s.name) },
    grid: { left: 4, right: 8, top: 32, bottom: 4, containLabel: true },
    tooltip: tooltipRows(t),
    xAxis: { type: "category", data: months.map((m) => monthLabel(m, true)) },
    yAxis: { type: "value", axisLabel: { formatter: axisMoney } },
    series: series.map((s) => ({
      id: s.key,
      name: s.name,
      type: "bar",
      stack: "spend",
      groupId: s.groupId,
      itemStyle: s.key === "uncategorized" ? uncategorized(t) : s.key === "moved_out" ? { color: t.text3 } : undefined,
      data: s.values.map((v, i) => (months[i] === currentMonth ? { value: v, itemStyle: partial(t) } : v)),
    })),
  };
}

export interface MonthFlow {
  month: string;
  income_cents: number;
  spending_cents: number;
  net_cents: number;
  savings_rate?: number | null;
}

export function cashflowOption(months: MonthFlow[], t: ThemeTokens, currentMonth: string, withRate = false) {
  const mark = (m: string, v: number) => (m === currentMonth ? { value: v, itemStyle: partial(t) } : { value: v });
  return {
    legend: { top: 0, left: 0 },
    grid: { left: 4, right: withRate ? 40 : 8, top: 32, bottom: 4, containLabel: true },
    tooltip: {
      ...tooltipRows(t),
      formatter: (items: { axisIndex: number; dataIndex: number }[]) => {
        const m = months[items[0]?.dataIndex ?? 0];
        if (!m) return "";
        const rate = m.savings_rate == null ? "—" : `${Math.round(m.savings_rate * 100)}%`;
        return `<div style="font-family:IBM Plex Mono;color:${t.text3}">${monthLabel(m.month)}</div>` +
          `<div>Income <b style="float:right;margin-left:16px">${money(m.income_cents / 100, { plus: true })}</b></div>` +
          `<div>Spending <b style="float:right;margin-left:16px">${money(m.spending_cents / 100)}</b></div>` +
          `<div>Net <b style="float:right;margin-left:16px">${money(m.net_cents / 100, { plus: true })}</b></div>` +
          `<div>Savings rate <b style="float:right;margin-left:16px">${rate}</b></div>` +
          `<div style="color:${t.accent};margin-top:4px">Click → transactions</div>`;
      },
    },
    xAxis: { type: "category", data: months.map((m) => monthLabel(m.month, true)) },
    yAxis: [
      { type: "value", axisLabel: { formatter: axisMoney } },
      ...(withRate ? [{
        type: "value", max: 100, splitLine: { show: false }, axisLabel: { formatter: "{value}%" },
        // 0–100% (DESIGN.md §6), extended down to −100% when a month spent more than it earned.
        min: months.some((m) => (m.savings_rate ?? 0) < 0) ? -100 : 0,
      }] : []),
    ],
    series: [
      { name: "Income", type: "bar", stack: "flow", color: t.pos, data: months.map((m) => mark(m.month, dollars(m.income_cents))) },
      { name: "Spending", type: "bar", stack: "flow", color: t.neg, data: months.map((m) => mark(m.month, dollars(m.spending_cents))) },
      { name: "Net", type: "line", color: t.text, showSymbol: true, symbolSize: 5, data: months.map((m) => dollars(m.net_cents)) },
      ...(withRate
        ? [{
            name: "Savings rate", type: "line", yAxisIndex: 1, color: t.accent, lineStyle: { type: "dashed", width: 1.5 },
            data: months.map((m) => (m.savings_rate == null ? null : Math.max(-100, Math.round(m.savings_rate * 1000) / 10))),
          }]
        : []),
    ],
  };
}

/** Horizontal bars (Spending by category on the Dashboard). Uncategorized hatched. */
export function hbarOption(rows: { name: string; cents: number; uncategorized?: boolean; moved?: boolean }[], t: ThemeTokens) {
  const ordered = [...rows].reverse(); // ECharts draws the first category at the bottom
  return {
    grid: { left: 4, right: 56, top: 4, bottom: 4, containLabel: true },
    tooltip: { trigger: "item", valueFormatter: (v: number) => money(v) },
    xAxis: { type: "value", show: false },
    yAxis: { type: "category", data: ordered.map((r) => r.name), axisLine: { show: false } },
    series: [{
      type: "bar",
      barMaxWidth: 14,
      label: { show: true, position: "right", fontFamily: "IBM Plex Mono", fontSize: 11, color: t.text2, formatter: (p: { value: number }) => money(p.value) },
      data: ordered.map((r) => ({ value: dollars(Math.abs(r.cents)), itemStyle: r.uncategorized ? uncategorized(t) : { color: r.moved ? t.text3 : t.accent } })),
    }],
  };
}

export interface TreeNode {
  name: string;
  kind: string;
  id?: number | null;
  amount_cents: number;
  children?: TreeNode[];
}

export const nodeKey = (n: { kind: string; id?: number | null; name: string }) => `${n.kind}:${n.id ?? n.name}`;

/** Group → category treemap (DESIGN.md §6). `zoom` (a group's nodeKey) shows just that
 * group's categories; the page draws the breadcrumb. A tile is sized by its spending
 * children, so a category that nets positive (refunds) takes no room and its group isn't
 * smaller than its tiles; labels show the net (BUG-0005). */
export function treemapOption(nodes: TreeNode[], t: ThemeTokens, zoom: string | null = null) {
  type Tile = { name: string; value: number; net: number; node: object; itemStyle?: object; children?: Tile[] };
  const conv = (n: TreeNode, color?: string): Tile => {
    const kids = n.kind === "category" ? [] : (n.children ?? []).filter((c) => c.amount_cents < 0).map((c) => conv(c));
    const cents = kids.length ? kids.reduce((sum, k) => sum + Math.round(k.value * 100), 0) : Math.max(0, -n.amount_cents);
    return {
      name: n.name,
      value: dollars(cents),
      net: dollars(n.amount_cents),
      node: { kind: n.kind, id: n.id ?? null },
      itemStyle: n.kind === "uncategorized" ? uncategorized(t) : color ? { color } : undefined,
      children: kids.length ? kids : undefined,
    };
  };
  const spent = nodes.filter((n) => n.amount_cents < 0);
  const zi = zoom ? spent.findIndex((n) => nodeKey(n) === zoom) : -1;
  // Money moved out of a group (FEAT-0016) is neutral grey, not a category colour.
  const color = (i: number) => (spent[i].kind === "moved_out" ? t.text3 : t.chart[i % t.chart.length]);
  const data = zi >= 0
    ? (conv(spent[zi], color(zi)).children ?? []).map((k) => ({ ...k, itemStyle: spent[zi].kind === "uncategorized" ? uncategorized(t) : { color: color(zi) } }))
    : spent.map((n, i) => conv(n, color(i)));
  type P = { name: string; value: number; data?: { net?: number } };
  const net = (p: P) => p.data?.net ?? -p.value;
  return {
    tooltip: { formatter: (p: P) => `${p.name}<br/><b>${money(net(p))}</b>` },
    series: [{
      type: "treemap",
      roam: false,
      nodeClick: false,
      leafDepth: 1,
      breadcrumb: { show: false }, // ours is above the chart
      top: 0, left: 0, right: 0, bottom: 0,
      upperLabel: { show: true, height: 20, color: t.text },
      label: { formatter: (p: P) => `${p.name}\n${money(-net(p), { cents: false })}` },
      data,
    }],
  };
}

export function sparkOption(values: number[], color: string, area = false) {
  return {
    grid: { left: 2, right: 4, top: 4, bottom: 4, containLabel: false },
    xAxis: { type: "category", show: false, boundaryGap: false, data: values.map((_, i) => i) },
    yAxis: { type: "value", show: false, min: "dataMin", max: "dataMax" },
    series: [{
      type: "line", silent: true, data: values, color, lineStyle: { width: 1.25 }, showSymbol: false,
      areaStyle: area ? { opacity: 0.15 } : undefined,
      markPoint: { symbol: "circle", symbolSize: 4, label: { show: false }, data: [{ coord: [values.length - 1, values.at(-1) ?? 0] }] },
    }],
    animation: false,
  };
}

/** Balance lines on a time axis (DESIGN.md §8 Balances). A point is an end-of-day balance
 * held until the next one, so lines step at the end. `area` fills the net-worth chart. */
export function balanceOption(
  lines: { name: string; points: { date: string; balance_cents: number }[]; colorIndex?: number }[],
  t: ThemeTokens,
  opts: { area?: boolean; legend?: boolean } = {},
) {
  return {
    legend: opts.legend ? { top: 0, left: 0 } : undefined,
    grid: { left: 4, right: 12, top: opts.legend ? 32 : 12, bottom: 4, containLabel: true },
    tooltip: {
      trigger: "axis",
      valueFormatter: (v: number) => money(v),
      extraCssText: `border-radius:4px;color:${t.text}`,
    },
    xAxis: { type: "time" },
    yAxis: { type: "value", scale: !opts.area, axisLabel: { formatter: axisMoney } },
    series: lines.map((l, i) => ({
      name: l.name,
      type: "line",
      step: "end",
      showSymbol: l.points.length === 1, // a one-day range would draw nothing (BUG-0006)
      // Colour by the account's place in the full list, so isolating one keeps its colour.
      color: opts.area ? t.accent : t.chart[(l.colorIndex ?? i) % t.chart.length],
      areaStyle: opts.area ? { opacity: 0.15 } : undefined,
      data: l.points.map((p): [string, number] => [p.date, dollars(p.balance_cents)]),
    })),
  };
}

/** Cash-flow forecast (FEAT-0009): the expected balance (solid for 30 days, then dashed:
 * less certain), a shaded band from worst to best case, the lowest point, and the
 * warning level. */
export function forecastOption(
  points: { date: string; balance_cents: number; low_cents: number; high_cents: number }[],
  lowest: { date: string; balance_cents: number },
  warningCents: number,
  t: ThemeTokens,
) {
  const line = (p: (typeof points)[number]): [string, number] => [p.date, dollars(p.balance_cents)];
  const near = points.slice(0, 31);
  const later = points.length > 31 ? points.slice(30) : [];
  return {
    grid: { left: 4, right: 12, top: 12, bottom: 4, containLabel: true },
    tooltip: {
      trigger: "axis",
      valueFormatter: (v: number) => money(v),
      extraCssText: `border-radius:4px;color:${t.text}`,
    },
    xAxis: { type: "time" },
    yAxis: { type: "value", scale: true, axisLabel: { formatter: axisMoney } },
    series: [
      // The band: an invisible base at the worst case, then the width up to the best case.
      {
        name: "Worst case", type: "line", stack: "band", symbol: "none", lineStyle: { opacity: 0 },
        data: points.map((p): [string, number] => [p.date, dollars(p.low_cents)]),
        tooltip: { show: false },
      },
      {
        name: "Range", type: "line", stack: "band", symbol: "none", lineStyle: { opacity: 0 },
        areaStyle: { color: t.accent, opacity: 0.12 },
        data: points.map((p): [string, number] => [p.date, dollars(p.high_cents - p.low_cents)]),
        tooltip: { show: false },
      },
      {
        name: "Expected", type: "line", symbol: "none", color: t.accent, data: near.map(line),
        markLine: {
          symbol: "none", silent: true, label: { formatter: "warning", color: t.text3 },
          lineStyle: { color: t.neg, type: "dotted" }, data: [{ yAxis: dollars(warningCents) }],
        },
        markPoint: {
          symbol: "circle", symbolSize: 8, itemStyle: { color: t.neg },
          label: { show: false }, data: [{ coord: [lowest.date, dollars(lowest.balance_cents)] }],
        },
      },
      ...(later.length
        ? [{ name: "Expected (later)", type: "line", symbol: "none", color: t.accent, lineStyle: { type: "dashed" }, data: later.map(line) }]
        : []),
    ],
  };
}

/** Budget vs actual by month (plan M6): actual bars (over budget in the negative color)
 * and the budget as a stepped line. */
export function budgetHistoryOption(
  points: { month: string; budget_cents: number; spent_cents: number }[],
  t: ThemeTokens,
) {
  return {
    legend: { top: 0, left: 0 },
    grid: { left: 4, right: 8, top: 32, bottom: 4, containLabel: true },
    tooltip: tooltipRows(t),
    xAxis: { type: "category", data: points.map((p) => monthLabel(p.month, true)) },
    yAxis: { type: "value", axisLabel: { formatter: axisMoney } },
    series: [
      {
        name: "Actual",
        type: "bar",
        color: t.accent,
        data: points.map((p) => ({
          value: dollars(p.spent_cents),
          ...(p.spent_cents > p.budget_cents ? { itemStyle: { color: t.neg } } : {}),
        })),
      },
      {
        name: "Budget",
        type: "line",
        step: "middle",
        color: t.text,
        lineStyle: { type: "dashed", width: 1.5 },
        showSymbol: false,
        data: points.map((p) => dollars(p.budget_cents)),
      },
    ],
  };
}

/** Review › Groups detail (DESIGN.md §8, FEAT-0013): the group's rows per month. Bars show
 * the size; colour shows the sign (spending negative, refunds/income positive). */
export function groupMonthlyOption(months: { month: string; cents: number; count: number }[], t: ThemeTokens) {
  return {
    grid: { left: 4, right: 8, top: 8, bottom: 4, containLabel: true },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "shadow" },
      // Reads only the data item, so everything shown is in the option (see optionKey).
      formatter: (items: { data?: { month: string; cents: number; count: number } }[]) => {
        const m = items[0]?.data;
        return m ? `${monthLabel(m.month)}<br/><b>${money(m.cents / 100, { plus: true })}</b> · ${m.count} rows` : "";
      },
    },
    xAxis: { type: "category", data: months.map((m) => monthLabel(m.month, true)) },
    yAxis: { type: "value", axisLabel: { formatter: axisMoney } },
    series: [{
      type: "bar",
      data: months.map((m) => ({ ...m, value: dollars(Math.abs(m.cents)), itemStyle: { color: m.cents < 0 ? t.neg : t.pos } })),
    }],
  };
}

/** A key that changes whenever an option would draw differently, formatter code included,
 * so EChart can skip re-setting a chart on unrelated re-renders (BUG-0005). Rule: anything
 * a formatter shows must be in the option itself (e.g. on the data item), not only in a
 * closure, or a change to it alone won't redraw. */
let unique = 0;
export function optionKey(option: unknown): string {
  try {
    return JSON.stringify(option, (_k, v: unknown) => (typeof v === "function" ? `fn:${String(v)}` : v));
  } catch {
    return `unkeyable:${++unique}`; // e.g. a cycle: always redraw
  }
}

/** Monthly principal vs interest of a loan's payments (FEAT-0018). Payments the lender's
 * file did not split are left out rather than guessed. Dollars, oldest month first. */
export function principalInterestOption(
  payments: { date: string; principal_cents?: number | null; interest_cents?: number | null }[],
  t: ThemeTokens,
) {
  const byMonth = new Map<string, { principal: number; interest: number }>();
  for (const p of payments) {
    if (p.principal_cents == null || p.interest_cents == null) continue;
    const m = p.date.slice(0, 7);
    const b = byMonth.get(m) ?? { principal: 0, interest: 0 };
    b.principal += p.principal_cents;
    b.interest += p.interest_cents;
    byMonth.set(m, b);
  }
  const months = [...byMonth.keys()].sort();
  const bar = (name: string, color: string, pick: (b: { principal: number; interest: number }) => number) => ({
    name,
    type: "bar",
    stack: "payment",
    color,
    itemStyle: { borderColor: t.bg, borderWidth: 1 }, // the 2px gap between stacked fills
    data: months.map((m) => dollars(pick(byMonth.get(m)!))),
  });
  return {
    legend: { top: 0, left: 0 },
    grid: { left: 4, right: 8, top: 32, bottom: 4, containLabel: true },
    tooltip: tooltipRows(t),
    xAxis: { type: "category", data: months.map((m) => monthLabel(m, true)) },
    yAxis: { type: "value", axisLabel: { formatter: axisMoney } },
    series: [bar("Principal", t.chart[0], (b) => b.principal), bar("Interest", t.chart[1], (b) => b.interest)],
  };
}
