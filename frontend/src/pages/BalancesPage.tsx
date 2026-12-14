import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, errorText } from "../api/client";
import type { components } from "../api/schema";
import EChart, { useChartTheme } from "../components/EChart";
import ErrorBox from "../components/ErrorBox";
import ForecastPanel from "../components/ForecastPanel";
import Page from "../components/Page";
import { accountLabel, accountOption } from "../lib/accounts";
import { monthEndValues } from "../lib/balances";
import { balanceOption, sparkOption } from "../lib/charts";
import { GlobalFilterBar, useAccounts, useGlobalFilters } from "../lib/filters";
import { formatCents, formatDate, signClass } from "../lib/money";
import { rangeLabel } from "../lib/range";
import { scopeLabel } from "../lib/scope";

type Balances = components["schemas"]["BalancesOut"];

/** An account's posted rows in the range, transfers included (they move balances). */
function rowsUrl(accountId: number, start?: string | null, end?: string | null): string {
  const p = new URLSearchParams({ account_id: String(accountId), status: "posted", from: "balances" });
  if (start) p.set("start", start);
  if (end) p.set("end", end);
  return `/review/grid?${p}`;
}

/**
 * Balances & net worth (DESIGN.md §8, plan M5): a wide net-worth chart, per-account
 * end-of-day balance lines, and the account table whose footer is net worth. Bank balances
 * are Chase's own Balance column; cards are opening balance + running sum. Pending rows
 * are never in a balance. External accounts show money sent and received only.
 */
export default function BalancesPage() {
  const f = useGlobalFilters();
  const accounts = useAccounts();
  const { tokens } = useChartTheme();
  const [params, setParams] = useSearchParams();
  const view = params.get("view") === "forecast" ? "forecast" : "history"; // FEAT-0009
  const setView = (v: string) => setParams((p) => {
    const n = new URLSearchParams(p);
    if (v === "forecast") n.set("view", v);
    else n.delete("view");
    return n;
  });
  const [data, setData] = useState<Balances | null>(null);
  const [only, setOnly] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const { start, end } = f.range;
  const sq = f.query; // group_id / account_id (FEAT-0016)
  const ready = f.scope !== null;
  const acct = f.accountId ?? undefined;

  useEffect(() => {
    if (!ready) return; // the default group decides the scope
    let live = true; // ignore responses for superseded filters
    void api.GET("/api/analytics/balances", {
      params: { query: { ...sq, start: start ?? undefined, end: end ?? undefined } },
    }).then(({ data: d, error: err }) => {
      if (!live) return;
      setData(d ?? null); // a failed load must not leave the previous filter's numbers
      setError(err ? errorText(err) : null);
    });
    return () => {
      live = false;
    };
  }, [sq, ready, start, end]);
  useEffect(() => setOnly(null), [sq, start, end]); // a new filter shows every account

  const subtypeOf = new Map(accounts.filter((x) => x.subtype).map((x) => [x.id, x.subtype]));
  const rows = data?.accounts ?? [];
  // "As of" only for accounts whose data is older than the newest import (BUG-0013).
  const newestData = rows.reduce<string | null>((m, a) => (a.last_date && (!m || a.last_date > m) ? a.last_date : m), null);
  const shown = only === null ? rows : rows.filter((a) => a.account_id === only);
  const netEnd = rows.reduce((n, a) => n + a.end_cents, 0);
  const netStart = rows.reduce((n, a) => n + a.start_cents, 0);
  const pending = rows.reduce((n, a) => n + a.pending_cents, 0);
  const title = acct !== undefined ? "Balance" : scopeLabel(f.scope, "Net worth");
  const range = data?.start && data.end ? `${data.start} → ${data.end}` : rangeLabel(f.range);

  return (
    <Page title="Balances" context={view === "forecast" ? "cash accounts · from today" : `${rangeLabel(f.range)} · end of day · pending excluded`}
      actions={<GlobalFilterBar f={f} accounts={accounts} />}>
      <nav className="tabs">
        <a href="#" className={view === "history" ? "active" : ""} onClick={(e) => { e.preventDefault(); setView("history"); }}>History</a>
        <a href="#" className={view === "forecast" ? "active" : ""} onClick={(e) => { e.preventDefault(); setView("forecast"); }}>Forecast</a>
      </nav>
      {view === "forecast" ? <ForecastPanel scope={f.scope} query={sq} /> : <>
      {error && <ErrorBox message={error} />}
      <section className="panel">
        <div className="panel-head">
          <span className="panel-title">{title}</span>
          <span className="mono">
            <span className={signClass(netEnd)}>{formatCents(netEnd, { plus: false })}</span>
            <span className="muted"> · Δ range </span>
            <span className={signClass(netEnd - netStart)}>{formatCents(netEnd - netStart)}</span>
          </span>
        </div>
        <div style={{ padding: "8px 12px" }}>
          {error ? null : data && data.net_worth.length > 0
            ? <EChart option={balanceOption([{ name: title, points: data.net_worth }], tokens, { area: true })} height={280} />
            : <div className="empty">
                {acct !== undefined && accounts.find((a) => a.id === acct)?.kind === "external"
                  ? "This is an external account: it has no balance, only money sent and received (below)."
                  : "No balances yet. Import an account's activity first."}
              </div>}
        </div>
        <div className="panel-foot mono muted">
          <span>{range} · {acct !== undefined ? "one account" : f.scope?.kind === "group" ? `Σ ${f.scope.name}'s tracked accounts` : "Σ tracked accounts, external accounts excluded"}</span>
        </div>
      </section>

      {rows.length > 1 && (
        <section className="panel">
          <div className="panel-head">
            <span className="panel-title">Balance by account</span>
            {only !== null
              ? <button onClick={() => setOnly(null)}>Show all accounts</button>
              : <span className="mono muted">click an account below to isolate it</span>}
          </div>
          <div style={{ padding: "8px 12px" }}>
            <EChart option={balanceOption(shown.map((a) => ({ name: accountLabel(a), points: a.points, colorIndex: rows.indexOf(a) })), tokens, { legend: true })}
              height={260} />
          </div>
        </section>
      )}

      <section className="panel">
        <table className="grid">
          <thead>
            <tr>
              <th>Account</th><th>Type</th><th className="num">Opening USD</th><th className="num">Current</th>
              <th className="num">Δ range</th><th>Trend</th><th className="num">Pending (excl.)</th><th />
            </tr>
          </thead>
          <tbody>
            {rows.map((a) => (
              <tr key={a.account_id} className={`selectable ${only === a.account_id ? "selected" : ""}`}
                onClick={() => setOnly(only === a.account_id ? null : a.account_id)}>
                <td><span>{accountOption(a)}</span>{a.archived && <span className="muted"> · archived</span>}</td>
                <td className="muted">{subtypeOf.get(a.account_id) ?? a.kind}{a.source === "running" ? " · running sum" : a.source === "valuation" ? " · values" : ""}</td>
                <td className={`num mono ${signClass(a.opening_cents)}`}>
                  {a.source === "running" && !a.opening_set
                    ? <Link to="/accounts" className="warn-text" onClick={(e) => e.stopPropagation()}
                        title="Set the opening balance in Accounts (owed is negative). If it really was 0.00, set its date to confirm.">not set</Link>
                    : formatCents(a.opening_cents, { plus: false })}
                </td>
                <td className={`num mono ${signClass(a.end_cents)}`}
                  title={a.last_date && newestData && a.last_date < newestData ? `Carried from ${a.last_date}, the last imported day` : undefined}>
                  {formatCents(a.end_cents, { plus: false })}
                  {a.last_date && newestData && a.last_date < newestData && (
                    <div className="muted small">as of {formatDate(a.last_date)}</div>
                  )}
                </td>
                <td className={`num mono ${signClass(a.end_cents - a.start_cents)}`}>{formatCents(a.end_cents - a.start_cents)}</td>
                <td style={{ width: 120 }}>
                  {a.points.length > 1 && <EChart option={sparkOption(monthEndValues(a.points), tokens.accent)} height={24} />}
                </td>
                <td className="num mono muted">{a.pending_cents ? formatCents(a.pending_cents) : ""}</td>
                <td>
                  {a.kind === "liability" && (
                    <><Link to={`/loans/${a.account_id}`} onClick={(e) => e.stopPropagation()}>loan →</Link>{" "}</>
                  )}
                  <Link to={rowsUrl(a.account_id, data?.start, data?.end)} onClick={(e) => e.stopPropagation()}>rows →</Link>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {rows.length === 0 && <div className="empty">No tracked accounts.</div>}
        <div className="panel-foot mono grid-foot">
          <span>{rows.length} accounts · {title} = Σ current</span>
          <span className={signClass(netEnd)}>{formatCents(netEnd, { plus: false })}</span>
          <span>Δ range <span className={signClass(netEnd - netStart)}>{formatCents(netEnd - netStart)}</span></span>
          {pending !== 0 && <span className="muted">pending {formatCents(pending)} not in balances</span>}
        </div>
      </section>

      {(data?.external.length ?? 0) > 0 && (
        <section className="panel">
          <div className="panel-head">
            <span className="panel-title">External accounts</span>
            <span className="mono muted">not in net worth · linked transfers only</span>
          </div>
          <table className="grid">
            <thead><tr><th>Account</th><th className="num">Sent</th><th className="num">Received</th><th className="num">Net</th></tr></thead>
            <tbody>
              {data?.external.map((e) => (
                <tr key={e.account_id}>
                  <td><span className="mono">↗ ··{e.last4}</span> {e.name}</td>
                  <td className="num mono xfer">{formatCents(e.sent_cents)}</td>
                  <td className="num mono xfer">{formatCents(e.received_cents)}</td>
                  <td className="num mono">{formatCents(e.sent_cents + e.received_cents)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
      </>}
    </Page>
  );
}
