import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, errorText } from "../api/client";
import type { components } from "../api/schema";
import EChart, { useChartTheme } from "../components/EChart";
import ErrorBox from "../components/ErrorBox";
import Page from "../components/Page";
import StatTile from "../components/StatTile";
import { cashflowOption } from "../lib/charts";
import { gridUrl } from "../lib/drill";
import { GlobalFilterBar, useAccounts, useGlobalFilters } from "../lib/filters";
import { formatCents, formatRate, formatTransfer, signClass } from "../lib/money";
import { iso, monthBounds, monthLabel, rangeLabel } from "../lib/range";

type Month = components["schemas"]["MonthOut"];
type Summary = components["schemas"]["SummaryOut"];

const rate = formatRate;

/**
 * Cash flow (DESIGN.md §8): diverging income/spending bars with a net line and savings
 * rate, a per-month table, and a stat strip for the range. Transfers and pending rows are
 * excluded and shown separately.
 */
export default function CashFlowPage() {
  const f = useGlobalFilters();
  const accounts = useAccounts();
  const nav = useNavigate();
  const { tokens } = useChartTheme();
  const [months, setMonths] = useState<Month[]>([]);
  const [sum, setSum] = useState<Summary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const { start, end } = f.range;
  const sq = f.query; // group_id / account_id (FEAT-0016)
  const ready = f.scope !== null;
  const thisMonth = iso(new Date()).slice(0, 7);

  useEffect(() => {
    if (!ready) return; // the default group decides the scope
    const query = { ...sq, start: start ?? undefined, end: end ?? undefined };
    let live = true; // ignore responses for superseded filters
    void Promise.all([
      api.GET("/api/analytics/monthly", { params: { query } }),
      api.GET("/api/analytics/summary", { params: { query } }),
    ]).then(([m, s]) => {
      if (!live) return;
      if (m.data) setMonths(m.data);
      if (s.data) setSum(s.data);
      const err = m.error ?? s.error;
      setError(err ? errorText(err) : null);
    });
    return () => {
      live = false;
    };
  }, [sq, ready, start, end]);

  // A month's drill-down stays inside the selected range.
  const drillMonth = (month: string) => {
    const b = monthBounds(month);
    nav(gridUrl({
      start: start && start > b.start ? start : b.start,
      end: end && end < b.end ? end : b.end,
      ...sq,
      from: "cash-flow",
    }));
  };
  const drillAll = (kind?: "income" | "spending") =>
    nav(gridUrl({ start, end, ...sq, kind, from: "cash-flow" }));
  const cumulative = months.reduce<number[]>((acc, m) => [...acc, (acc.at(-1) ?? 0) + m.net_cents], []);

  return (
    <Page title="Cash flow" context={`${rangeLabel(f.range)} · transfers excluded`} actions={<GlobalFilterBar f={f} accounts={accounts} />}>
      {error && <ErrorBox message={error} />}
      {sum && (
        <section className="panel stat-strip">
          <StatTile label="Income" value={formatCents(sum.income_cents)} valueClass="pos" onClick={() => drillAll("income")} />
          <StatTile label="Spending" value={formatCents(sum.spending_cents)} valueClass="neg" onClick={() => drillAll("spending")} />
          <StatTile label="Net" value={formatCents(sum.net_cents)} valueClass={signClass(sum.net_cents)}
            delta={<>A + B · savings rate {rate(sum.savings_rate)}</>} onClick={() => drillAll()} />
          <StatTile label="Excluded" value={formatTransfer(sum.transfers_out_cents)} valueClass="xfer"
            delta={<>{sum.transfers_count} transfer rows · {sum.pending_count} pending ({formatCents(sum.pending_cents)})</>} />
        </section>
      )}
      <section className="panel">
        <div className="panel-head">
          <span className="panel-title">Income vs spending · net · savings rate</span>
          <span className="mono muted">click a month → transactions</span>
        </div>
        <div style={{ padding: "8px 12px" }}>
          <EChart option={cashflowOption(months, tokens, thisMonth, true)} height={320}
            onClick={(p) => months[p.dataIndex] && drillMonth(months[p.dataIndex].month)} />
        </div>
      </section>
      <section className="panel">
        <div className="scroll" style={{ maxHeight: 480 }}>
          <table className="grid">
            <thead>
              <tr><th>Month</th><th className="num">Income</th><th className="num">Spending</th><th className="num">Net</th>
                <th className="num">Savings rate</th><th className="num">Cumulative net</th><th className="num">Transfers out (excl.)</th><th className="num">Txns</th></tr>
            </thead>
            <tbody>
              {[...months].reverse().map((m) => {
                const i = months.indexOf(m);
                return (
                  <tr key={m.month} className="selectable" onClick={() => drillMonth(m.month)}>
                    <td className="mono">{monthLabel(m.month)}{m.month === thisMonth && <span className="muted"> · to date</span>}</td>
                    <td className="num mono pos">{formatCents(m.income_cents)}</td>
                    <td className="num mono neg">{formatCents(m.spending_cents)}</td>
                    <td className={`num mono ${signClass(m.net_cents)}`}>{formatCents(m.net_cents)}</td>
                    <td className="num mono">{rate(m.savings_rate)}</td>
                    <td className={`num mono ${signClass(cumulative[i])}`}>{formatCents(cumulative[i])}</td>
                    <td className="num mono xfer">{formatTransfer(m.transfers_out_cents)}</td>
                    <td className="num mono muted">{m.count}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {months.length === 0 && <div className="empty">No transactions in this range.</div>}
        </div>
        {sum && (
          <div className="panel-foot mono grid-foot">
            <span>{months.length} months · {sum.count.toLocaleString()} rows</span>
            <span>Income <span className="pos">{formatCents(sum.income_cents)}</span></span>
            <span>Spending <span className="neg">{formatCents(sum.spending_cents)}</span></span>
            <span>Net <span className={signClass(sum.net_cents)}>{formatCents(sum.net_cents)}</span></span>
            <span className="xfer">Transfers {formatTransfer(sum.transfers_out_cents)} excl.</span>
          </div>
        )}
      </section>
    </Page>
  );
}
