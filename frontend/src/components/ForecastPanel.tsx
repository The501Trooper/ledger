import { useCallback, useEffect, useMemo, useState } from "react";
import { api, errorText } from "../api/client";
import type { components } from "../api/schema";
import EChart, { useChartTheme } from "./EChart";
import ErrorBox from "./ErrorBox";
import { forecastOption } from "../lib/charts";
import { project } from "../lib/forecast";
import { formatCents, formatDate, parseDollarsToCents } from "../lib/money";
import { amountText } from "../lib/recurring";
import { notifyGroupsChanged, type Scope } from "../lib/scope";

type Forecast = components["schemas"]["ForecastOut"];
type Item = components["schemas"]["ForecastItemOut"];
const DAYS = [30, 60, 90] as const;
const SOURCE: Record<string, string> = {
  recurring: "bill", income: "income", moved: "transfer", planned: "planned", pending: "pending",
};

/**
 * Balances › Forecast (FEAT-0009): the scope's cash balance projected day by day. Items
 * can be switched off for "what if"; planned one-offs and the warning level are edited
 * here. The line is drawn client-side (lib/forecast.ts).
 */
export default function ForecastPanel({ scope, query }: {
  scope: Scope | null;
  query: { group_id?: number; account_id?: number };
}) {
  const { tokens } = useChartTheme();
  const [days, setDays] = useState<(typeof DAYS)[number]>(60);
  const [data, setData] = useState<Forecast | null>(null);
  const [items, setItems] = useState<Item[]>([]);
  const [off, setOff] = useState<Set<string>>(new Set());
  const [band, setBand] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [form, setForm] = useState({ date: "", amount: "", kind: "out", note: "" });
  const [warning, setWarning] = useState("");
  const groupId = scope?.kind === "group" ? scope.id : null;
  const oneAccount = scope?.kind === "account"; // planned items belong to a group or All

  const load = useCallback(async () => {
    if (!scope) return;
    const [f, it] = await Promise.all([
      api.GET("/api/forecast", { params: { query: { ...query, days } } }),
      oneAccount
        ? Promise.resolve({ data: [] as Item[] })
        : api.GET("/api/forecast/items", { params: { query: { group_id: groupId ?? undefined } } }),
    ]);
    setData(f.data ?? null);
    setItems(it.data ?? []);
    setError(f.error ? errorText(f.error) : null);
    if (f.data) setWarning(formatCents(f.data.warning_cents, { plus: false }));
  }, [scope, query, days, groupId, oneAccount]);
  useEffect(() => {
    void load();
    const again = () => void load();
    window.addEventListener("ledger:recurring-changed", again);
    return () => window.removeEventListener("ledger:recurring-changed", again);
  }, [load]);

  const line = useMemo(() => (data ? project(data, off, band) : null), [data, off, band]);
  const warn = data?.warning_cents ?? 0;
  const toggle = (key: string) => setOff((s) => {
    const n = new Set(s);
    if (n.has(key)) n.delete(key);
    else n.add(key);
    return n;
  });

  async function addItem() {
    const c = parseDollarsToCents(form.amount);
    if (!form.date || c === null || c === 0) return setError("A planned item needs a date and an amount");
    const amount_cents = form.kind === "in" ? Math.abs(c) : -Math.abs(c);
    const { error: err } = await api.POST("/api/forecast/items", {
      body: { group_id: groupId, date: form.date, amount_cents, note: form.note },
    });
    if (err) return setError(errorText(err));
    setForm({ date: "", amount: "", kind: "out", note: "" });
    await load();
  }

  async function removeItem(id: number) {
    await api.DELETE("/api/forecast/items/{item_id}", { params: { path: { item_id: id } } });
    await load();
  }

  async function saveWarning() {
    const c = parseDollarsToCents(warning);
    if (groupId === null || c === null || c === warn) return;
    const { error: err } = await api.PATCH("/api/account-groups/{group_id}", {
      params: { path: { group_id: groupId } }, body: { forecast_warning_cents: c },
    });
    if (err) return setError(errorText(err));
    notifyGroupsChanged();
    await load();
  }

  return (
    <>
      {error && <ErrorBox message={error} />}
      <section className="panel">
        <div className="panel-head">
          <span className="panel-title">
            {line ? (
              <>
                Lowest <span className={line.lowest.balance_cents < warn ? "neg" : ""}>{formatCents(line.lowest.balance_cents, { plus: false })}</span>
                {" "}on {formatDate(line.lowest.date)} expected
                {" · "}<span className={line.worst.balance_cents < warn ? "neg" : "muted"}>{formatCents(line.worst.balance_cents, { plus: false })}</span> worst case
              </>
            ) : "Forecast"}
          </span>
          <span className="chips">
            {DAYS.map((d) => (
              <button key={d} className={`chip ${d === days ? "active" : ""}`} onClick={() => setDays(d)}>{d} days</button>
            ))}
          </span>
        </div>
        {line && (
          <div style={{ padding: "8px 12px" }}>
            <EChart option={forecastOption(line.points, line.lowest, warn, tokens)} height={300} />
          </div>
        )}
        <div className="panel-foot mono">
          <label className="check">
            <input type="checkbox" checked={band} onChange={(e) => setBand(e.target.checked)} />
            {" "}Everyday spending (avg {data?.band_days ?? 90} days): {formatCents(data?.daily_spend_cents ?? 0)} a day, on the expected line
          </label>
          {groupId !== null && (
            <label>Warn below <input className="num mono budget-input" value={warning}
              onChange={(e) => setWarning(e.target.value)} onBlur={() => void saveWarning()}
              onKeyDown={(e) => e.key === "Enter" && void saveWarning()} /></label>
          )}
          <span>Today {formatCents(data?.start_balance_cents ?? 0, { plus: false })}</span>
        </div>
      </section>

      <section className="panel">
        <div className="panel-head">
          <span className="panel-title">Expected · {data?.entries.length ?? 0}</span>
          <span className="mono muted">untick an item to see the forecast without it</span>
        </div>
        <table className="grid">
          <thead><tr><th /><th>Date</th><th>Item</th><th>Kind</th><th className="num">USD</th></tr></thead>
          <tbody>
            {(data?.entries ?? []).map((e) => (
              <tr key={e.key} className={off.has(e.key) ? "muted" : ""}>
                <td><input type="checkbox" aria-label={`Include ${e.label}`} checked={!off.has(e.key)} onChange={() => toggle(e.key)} /></td>
                <td className="mono">{formatDate(e.date)}{e.late && <span className="badge warning" style={{ marginLeft: 6 }}>late</span>}</td>
                <td>{e.label}</td>
                <td><span className="badge neutral">{SOURCE[e.source] ?? e.source}</span></td>
                <td className={`num mono ${e.amount_cents < 0 ? "neg" : "pos"}`}>
                  {amountText({ expected_cents: e.amount_cents, min_cents: e.min_cents, max_cents: e.max_cents })}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {data && data.entries.length === 0 && (
          <div className="empty">Nothing expected yet. Confirm recurring bills and income on the Recurring page, or plan an item below.</div>
        )}
      </section>

      {oneAccount ? (
        <div className="empty">Planned one-offs belong to a group or All accounts. Pick one in the scope menu to see or add them.</div>
      ) : (
      <section className="panel">
        <div className="panel-head"><span className="panel-title">Planned one-offs</span>
          <span className="mono muted">removed a week after their date</span></div>
        <table className="grid">
          <tbody>
            {items.map((i) => (
              <tr key={i.id}>
                <td className="mono">{formatDate(i.date)}</td>
                <td>{i.note || <span className="muted">—</span>}</td>
                <td className={`num mono ${i.amount_cents < 0 ? "neg" : "pos"}`}>{formatCents(i.amount_cents)}</td>
                <td className="num"><button className="danger" onClick={() => void removeItem(i.id)}>Delete</button></td>
              </tr>
            ))}
          </tbody>
        </table>
        <div className="toolbar">
          <input type="date" aria-label="Date" value={form.date} onChange={(e) => setForm({ ...form, date: e.target.value })} />
          <select aria-label="Direction" value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
            <option value="out">Money out</option>
            <option value="in">Money in</option>
          </select>
          <input className="num mono budget-input" aria-label="Amount" placeholder="amount" value={form.amount}
            onChange={(e) => setForm({ ...form, amount: e.target.value })} />
          <input aria-label="Note" placeholder="Property tax, refund…" value={form.note} maxLength={200}
            onChange={(e) => setForm({ ...form, note: e.target.value })} />
          <button className="primary" onClick={() => void addItem()}>Add</button>
        </div>
      </section>
      )}
    </>
  );
}
