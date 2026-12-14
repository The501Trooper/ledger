import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, errorText, type Coverage, type Progress, type ReviewGroup } from "../api/client";
import EChart, { useChartTheme } from "../components/EChart";
import ErrorBox from "../components/ErrorBox";
import Page from "../components/Page";
import BudgetBar from "../components/BudgetBar";
import StatTile from "../components/StatTile";
import { accountOption } from "../lib/accounts";
import { monthEndValues, valueAt } from "../lib/balances";
import { monthShift, paceFor } from "../lib/budgets";
import { pastAverage, STALE_AFTER_DAYS, staleAccounts, useToday } from "../lib/dashboard";
import { project } from "../lib/forecast";
import { scopeLabel } from "../lib/scope";
import { flagsFor, upcoming } from "../lib/recurring";
import { cashflowOption, hbarOption, sparkOption } from "../lib/charts";
import { gridUrl } from "../lib/drill";
import { GlobalFilterBar, useAccounts, useGlobalFilters } from "../lib/filters";
import { formatCents, formatDate, formatRate, magnitudeChange, signClass } from "../lib/money";
import { iso, monthBounds, monthLabel, presetRange } from "../lib/range";
import type { components } from "../api/schema";

type Month = components["schemas"]["MonthOut"];
type Breakdown = components["schemas"]["BreakdownOut"];
type Balances = components["schemas"]["BalancesOut"];
type BudgetMonth = components["schemas"]["BudgetMonthOut"];
type RecurringList = components["schemas"]["RecurringListOut"];

/** ▲/▼ compare magnitudes, so "spending ▲" always means more money went out. */
function delta(cur: number, prev: number, label: string) {
  const pct = magnitudeChange(cur, prev);
  if (pct === null) return <span className="muted">no {label} to compare</span>;
  return (
    <span>
      {pct > 0 ? "▲" : "▼"} {Math.abs(pct).toFixed(1)}% vs all of {label} · {formatCents(cur - prev)}
    </span>
  );
}

/**
 * Dashboard (DESIGN.md §8): month-to-date stat strip with 12-month sparklines, the
 * unprocessed callout, spending by group MTD, top payees MTD, cash flow for 12 months and
 * balances. Budgets and recurring arrive with M6–M7 (M4 plan ruling 3).
 */
export default function DashboardPage() {
  const f = useGlobalFilters();
  const accounts = useAccounts();
  // Lowest point of the 60-day forecast in the current scope (FEAT-0009).
  const [forecast, setForecast] = useState<components["schemas"]["ForecastOut"] | null>(null);
  // Import reminder: coverage per account (independent of the scope and range).
  const [coverage, setCoverage] = useState<Coverage[]>([]);
  useEffect(() => {
    void api.GET("/api/accounts/coverage").then(({ data }) => data && setCoverage(data));
  }, []);
  const nav = useNavigate();
  const { tokens } = useChartTheme();
  const [months, setMonths] = useState<Month[]>([]);
  const [mtd, setMtd] = useState<Breakdown | null>(null);
  const [bal, setBal] = useState<Balances | null>(null);
  const [budget, setBudget] = useState<BudgetMonth | null>(null);
  const [recurring, setRecurring] = useState<RecurringList | null>(null);
  const [progress, setProgress] = useState<Progress | null>(null);
  const [topGroup, setTopGroup] = useState<ReviewGroup | null>(null);
  const [error, setError] = useState<string | null>(null);

  const today = useToday();
  const thisMonth = iso(today).slice(0, 7);
  const r12 = presetRange("12m", today);
  const range13 = { start: iso(new Date(today.getFullYear(), today.getMonth() - 12, 1)), end: r12.end };
  const mtdRange = presetRange("mtd", today);
  const sq = f.query; // group_id / account_id (FEAT-0016)
  const ready = f.scope !== null;
  const acct = f.accountId ?? undefined;

  useEffect(() => {
    if (!ready) return; // the default group decides the scope
    const q = { ...sq };
    let live = true; // ignore responses for a superseded account choice
    void Promise.all([
      api.GET("/api/analytics/monthly", { params: { query: { ...q, start: range13.start ?? undefined, end: range13.end ?? undefined } } }),
      api.GET("/api/analytics/spending", { params: { query: { ...q, start: mtdRange.start ?? undefined, end: mtdRange.end ?? undefined, top: 6 } } }),
      api.GET("/api/review/progress"),
      api.GET("/api/review/groups"),
      api.GET("/api/analytics/balances", { params: { query: { ...q, start: range13.start ?? undefined, end: range13.end ?? undefined } } }),
      api.GET("/api/budgets", { params: { query: { ...q, month: thisMonth } } }),
      api.GET("/api/recurring", { params: { query: { group_id: sq.group_id } } }),
    ]).then(([m, s, p, g, b, bu, rc]) => {
      if (!live) return;
      if (m.data) setMonths(m.data);
      if (s.data) setMtd(s.data);
      if (p.data) setProgress(p.data);
      if (g.data) setTopGroup(g.data[0] ?? null);
      if (b.data) setBal(b.data);
      if (bu.data) setBudget(bu.data);
      if (rc.data) setRecurring(rc.data);
      const err = m.error ?? s.error ?? p.error ?? g.error ?? b.error ?? bu.error ?? rc.error;
      setError(err ? errorText(err) : null);
    });
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the dates follow `today`
  }, [sq, ready, today]);

  useEffect(() => {
    if (!ready) return;
    let live = true;
    void api.GET("/api/forecast", { params: { query: { ...sq, days: 60 } } }).then(({ data }) => {
      if (live) setForecast(data ?? null);
    });
    return () => {
      live = false;
    };
  }, [sq, ready, today]);

  const cur = months.find((m) => m.month === thisMonth);
  // The comparison month (BUG-0005): last month, or this month a year earlier. The 13
  // months fetched cover both.
  const prevMonth = f.compare === "year" ? monthShift(thisMonth, -12) : monthShift(thisMonth, -1);
  const prev = months.find((m) => m.month === prevMonth);
  const avg = (k: "income_cents" | "spending_cents") => pastAverage(months, thisMonth, k);
  const series = (k: "income_cents" | "spending_cents") =>
    months.slice(-12).map((m) => Math.abs(m[k]) / 100);
  const prevLabel = monthLabel(prevMonth);
  const cash = months.slice(-12);
  const worth = bal?.net_worth ?? [];
  const worthNow = worth.at(-1)?.balance_cents ?? 0;
  const worthPrev = valueAt(worth, monthBounds(prevMonth).end);
  const worthLabel = acct !== undefined ? "Balance" : scopeLabel(f.scope, "Net worth");
  const used = (r: { spent_cents: number; budget_cents?: number | null }) =>
    r.budget_cents ? r.spent_cents / r.budget_cents : r.spent_cents > 0 ? Infinity : 0;
  // Same figure as the hatched Uncategorized bar and the Budgets footer (spending only).
  const uncatSpend = (mtd?.nodes ?? []).find((n) => n.kind === "uncategorized")?.amount_cents ?? 0;
  const stale = staleAccounts(coverage, accounts, today);
  const fc = forecast ? project(forecast, new Set(), true) : null;
  const fcWarn = forecast?.warning_cents ?? 0;
  // Bills only: paychecks have their place in the forecast (review of FEAT-0009).
  const soon = upcoming((recurring?.series ?? []).filter((s) => s.in_scope !== false && s.kind !== "income"), today, 14);
  const topBudgets = (budget?.rows ?? []).filter((r) => r.budget_cents != null)
    .sort((a, b) => used(b) - used(a)).slice(0, 5);
  const drillMonth = (i: number) => {
    const m = cash[i];
    if (!m) return;
    const b = monthBounds(m.month);
    nav(gridUrl({ ...b, ...sq, from: "dashboard" }));
  };

  // Groups that net positive this month (refunds only) are not bars; the footer names them
  // so the bars plus that line still reconcile to Spending MTD.
  const refundGroups = (mtd?.nodes ?? []).filter((n) => n.amount_cents > 0);
  const refundSum = refundGroups.reduce((n, g) => n + g.amount_cents, 0);
  const groupRows = (mtd?.nodes ?? []).filter((n) => n.amount_cents < 0).map((n) => ({
    name: n.name, cents: n.amount_cents, uncategorized: n.kind === "uncategorized", id: n.id,
    moved: n.kind === "moved_out", // FEAT-0016: money moved out of the group
  }));

  return (
    <Page
      title="Dashboard"
      context={`${monthLabel(thisMonth)} to date · ${today.toLocaleDateString("en-US", { month: "short", day: "numeric" })}`}
      actions={
        <>
          <GlobalFilterBar f={f} accounts={accounts} accountOnly compare />
          <Link to="/imports"><button className="primary">Import</button></Link>
        </>
      }
    >
      {error && <ErrorBox message={error} />}
      <section className="panel stat-strip">
        <StatTile label="Income · MTD" value={formatCents(cur?.income_cents ?? 0)} valueClass="pos"
          spark={series("income_cents")} sparkColor={tokens.pos}
          delta={<>{delta(cur?.income_cents ?? 0, prev?.income_cents ?? 0, prevLabel)}<br />12-mo avg {formatCents(Math.round(avg("income_cents")))}</>}
          onClick={() => nav(gridUrl({ ...mtdRange, ...sq, kind: "income", from: "dashboard" }))} />
        <StatTile label="Spending · MTD" value={formatCents(cur?.spending_cents ?? 0)} valueClass="neg"
          spark={series("spending_cents")} sparkColor={tokens.neg}
          delta={<>{delta(cur?.spending_cents ?? 0, prev?.spending_cents ?? 0, prevLabel)}<br />12-mo avg {formatCents(Math.round(avg("spending_cents")))}</>}
          onClick={() => nav(gridUrl({ ...mtdRange, ...sq, kind: "spending", from: "dashboard" }))} />
        <StatTile label="Net · MTD" value={formatCents(cur?.net_cents ?? 0)} valueClass={signClass(cur?.net_cents ?? 0)}
          spark={months.slice(-12).map((m) => m.net_cents / 100)} sparkColor={tokens.text}
          delta={<>Income + Spending · savings rate {formatRate(cur?.savings_rate)}</>}
          onClick={() => nav(gridUrl({ ...mtdRange, ...sq, from: "dashboard" }))} />
        <StatTile label={worthLabel} value={formatCents(worthNow, { plus: false })} valueClass={signClass(worthNow)}
          spark={monthEndValues(worth).slice(-13)} sparkColor={tokens.accent} sparkArea
          delta={worthPrev === null
            ? <span className="muted">no balance at the end of {prevLabel}</span>
            : <>{formatCents(worthNow - worthPrev)} vs end of {prevLabel}</>}
          onClick={() => nav("/balances")} />
        {fc && (
          <StatTile label="Lowest in 60 days" value={formatCents(fc.lowest.balance_cents, { plus: false })}
            valueClass={fc.lowest.balance_cents < fcWarn ? "neg" : ""}
            delta={<>on {formatDate(fc.lowest.date, today)} · worst case {formatCents(fc.worst.balance_cents, { plus: false })}</>}
            onClick={() => nav("/balances?view=forecast")} />
        )}
      </section>

      {stale.length > 0 && (
        <div className="callout" role="status">
          <span>
            <span className="warn-text">! No new data for over {STALE_AFTER_DAYS} days:</span>{" "}
            {stale.map((s, i) => (
              <span key={s.account.id}>
                {i > 0 && " · "}{s.account.name} <span className="mono muted">(last {formatDate(s.last, today)}, {s.days} days)</span>
              </span>
            ))}
          </span>
          <Link to="/imports">Import exports →</Link>
        </div>
      )}
      {progress && (progress.unprocessed > 0 || uncatSpend !== 0) && (
        <div className="callout">
          <span>
            <span className="warn-text">○ {progress.unprocessed.toLocaleString()} unprocessed transactions</span>{" "}
            <span className="progress-bar" aria-hidden>
              <span className="seg reviewed" style={{ width: `${(100 * progress.reviewed) / progress.total}%` }} />
              <span className="seg auto" style={{ width: `${(100 * progress.auto) / progress.total}%` }} />
              <span className="seg xfer-seg" style={{ width: `${(100 * progress.transfers) / progress.total}%` }} />
            </span>{" "}
            <span className="mono">{progress.processed.toLocaleString()} / {progress.total.toLocaleString()}</span>
            {uncatSpend !== 0 && (
              <> · <Link to={gridUrl({ ...mtdRange, ...sq, uncategorized: true, kind: "spending", from: "dashboard" })} className="mono">
                {formatCents(-uncatSpend, { plus: false })}</Link> <span className="muted">spent this month not yet in a category</span></>
            )}
            {topGroup && <span className="muted"> · biggest group <span className="mono">{topGroup.key}</span> ({topGroup.count})</span>}
          </span>
          <Link to="/review/groups">Review groups →</Link>
        </div>
      )}

      <div className="dash-row three">
        <section className="panel">
          <div className="panel-head"><span className="panel-title">Spending by group · MTD</span></div>
          {groupRows.length ? (
            <EChart option={hbarOption(groupRows, tokens)} height={Math.max(120, groupRows.length * 26)}
              onClick={(p) => {
                const r = groupRows[groupRows.length - 1 - p.dataIndex];
                if (!r) return;
                nav(gridUrl({ ...mtdRange, ...sq, from: "dashboard", kind: "spending",
                  ...(r.moved ? { moved: true } : r.uncategorized ? { uncategorized: true } : { category_group_id: r.id }) }));
              }} />
          ) : <div className="empty">No spending this month yet.</div>}
          <div className="panel-foot mono">
            <span>
              {groupRows.length} groups{refundGroups.length ? ` + ${refundGroups.length} net refund (${formatCents(refundSum)})` : ""} = Spending MTD
            </span>
            <span className="neg">{formatCents(mtd?.total_cents ?? 0)}</span>
          </div>
        </section>
        <section className="panel">
          <div className="panel-head">
            <span className="panel-title">Budgets · {monthLabel(thisMonth)}</span>
            <Link to="/budgets" className="mono">all →</Link>
          </div>
          {topBudgets.length ? (
            <table className="grid">
              <tbody>
                {topBudgets.map((r) => (
                  <tr key={r.category_id} className="selectable" onClick={() => nav(`/budgets?month=${thisMonth}`)}>
                    <td style={{ width: "40%" }}>{r.category}</td>
                    <td><BudgetBar spent={r.spent_cents} budget={r.budget_cents ?? 0} pace={paceFor(thisMonth, today)} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : <div className="empty">No budgets this month. <Link to="/budgets">Set some →</Link></div>}
          <div className="panel-foot mono">
            <span>{budget?.over_count ? <span className="neg">{budget.over_count} over · </span> : ""}budgeted spend / total budget</span>
            <span>{formatCents(budget?.budgeted_spent_cents ?? 0, { plus: false })} / {formatCents(budget?.budgeted_cents ?? 0, { plus: false })}</span>
          </div>
        </section>
        <section className="panel">
          <div className="panel-head">
            <span className="panel-title">Recurring · next 14 days</span>
            <Link to="/recurring" className="mono">all →</Link>
          </div>
          {soon.length ? (
            <table className="grid fixed">
              <colgroup><col style={{ width: 64 }} /><col /><col style={{ width: 84 }} /><col style={{ width: 84 }} /></colgroup>
              <tbody>
                {soon.slice(0, 8).map((r) => (
                  <tr key={r.id} className="selectable" onClick={() => nav("/recurring")}>
                    <td className="mono">{formatDate(r.next_expected_date, today)}</td>
                    <td className={r.payee_id === null ? "mono" : ""} title={r.name}>
                      {r.state === "detected" && <span className="muted">? </span>}{r.name}
                    </td>
                    <td>{flagsFor(r).map((fl) => <span key={fl.text} className={`badge ${fl.tone === "neg" ? "negative" : "warning"}`}>{fl.text}</span>)}</td>
                    <td className="num mono neg">{formatCents(r.expected_cents)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : <div className="empty">Nothing due in the next 14 days.</div>}
          <div className="panel-foot mono">
            <span>{soon.length} expected{soon.some((r) => r.state === "detected") ? " · ? = not yet confirmed" : ""}</span>
            <span className="neg">{formatCents(soon.reduce((n, r) => n + r.expected_cents, 0))}</span>
          </div>
        </section>
      </div>

      <div className="dash-row wide-left">
      <section className="panel">
        <div className="panel-head">
          <span className="panel-title">Cash flow · 12 months</span>
          <Link to="/cash-flow" className="mono">details →</Link>
        </div>
        <div style={{ padding: "8px 12px" }}>
          <EChart option={cashflowOption(cash, tokens, thisMonth)} height={260} onClick={(p) => drillMonth(p.dataIndex)} />
        </div>
        <div className="panel-foot mono muted">
          <span>transfers excluded · pending not counted · current month hatched</span>
        </div>
      </section>
      <section className="panel">
        <div className="panel-head">
          <span className="panel-title">Balances</span>
          <Link to="/balances" className="mono">details →</Link>
        </div>
        <table className="grid">
          <tbody>
            {(bal?.accounts ?? []).map((a) => (
              <tr key={a.account_id} className="selectable" onClick={() => nav(`/balances?acct=${a.account_id}`)}>
                <td>{accountOption(a)}</td>
                <td style={{ width: 80 }}>
                  {a.points.length > 1 && <EChart option={sparkOption(monthEndValues(a.points).slice(-13), tokens.accent)} height={22} />}
                </td>
                <td className={`num mono ${signClass(a.end_cents)}`}>{formatCents(a.end_cents, { plus: false })}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <div className="panel-foot mono">
          <span>{worthLabel} = Σ</span>
          <span className={signClass(worthNow)}>{formatCents(worthNow, { plus: false })}</span>
        </div>
      </section>
      </div>
    </Page>
  );
}
