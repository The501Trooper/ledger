import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api, errorText } from "../api/client";
import type { components } from "../api/schema";
import BudgetBar from "../components/BudgetBar";
import EChart, { useChartTheme } from "../components/EChart";
import ErrorBox from "../components/ErrorBox";
import Page from "../components/Page";
import { monthShift, paceFor } from "../lib/budgets";
import { budgetHistoryOption } from "../lib/charts";
import { gridUrl } from "../lib/drill";
import { ScopePicker, useAccounts, useGlobalFilters } from "../lib/filters";
import { formatCents, parseDollarsToCents } from "../lib/money";
import { iso, monthBounds, monthLabel } from "../lib/range";

type Month = components["schemas"]["BudgetMonthOut"];
type Row = components["schemas"]["BudgetRowOut"];
type History = components["schemas"]["BudgetHistoryPointOut"];
type Group = components["schemas"]["CategoryGroupOut"];

/** Tell the nav ("n over") that budgets changed. */
const changed = () => window.dispatchEvent(new Event("ledger:budgets-changed"));

/**
 * Budgets (DESIGN.md §8, plan M6): month picker, copy last month, grouped list with
 * progress bars and inline-editable amounts, unbudgeted spend flagged, a reconciling
 * footer and budget-vs-actual history. Actuals equal the Spending view's figures.
 */
export default function BudgetsPage() {
  const f = useGlobalFilters();
  const accounts = useAccounts();
  const nav = useNavigate();
  const { tokens } = useChartTheme();
  const [params, setParams] = useSearchParams();
  const thisMonth = iso(new Date()).slice(0, 7);
  const month = /^\d{4}-(0[1-9]|1[0-2])$/.test(params.get("month") ?? "") ? params.get("month")! : thisMonth;
  // Budgets belong to an account group or to All accounts, never to one account (FEAT-0016).
  const scope = f.scope?.kind === "account" ? ({ kind: "all" } as const) : f.scope;
  const group = scope?.kind === "group" ? scope : null;
  const groupId = group?.id;
  const sq = useMemo(() => (groupId !== undefined ? { group_id: groupId } : {}), [groupId]);
  const ready = f.scope !== null;
  const [data, setData] = useState<Month | null>(null);
  const [history, setHistory] = useState<History[]>([]);
  const [groups, setGroups] = useState<Group[]>([]);
  const [focus, setFocus] = useState<Row | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0); // bump to reload after an edit
  const reload = useCallback(() => setTick((n) => n + 1), []);

  useEffect(() => {
    void api.GET("/api/categories").then(({ data: d }) => d && setGroups(d));
  }, []);

  useEffect(() => {
    if (!ready) return; // the default group decides the scope
    let live = true; // ignore responses for a superseded month or scope
    void Promise.all([
      api.GET("/api/budgets", { params: { query: { month, ...sq } } }),
      api.GET("/api/budgets/history", {
        params: { query: { end_month: month, months: 12, ...sq, category_id: focus?.category_id } },
      }),
    ]).then(([m, h]) => {
      if (!live) return;
      setData(m.data ?? null);
      setHistory(h.data ?? []);
      const err = m.error ?? h.error;
      setError(err ? errorText(err) : null);
    });
    return () => {
      live = false;
    };
  }, [month, sq, ready, focus?.category_id, tick]);

  const setMonth = (m: string) =>
    setParams((p) => {
      const n = new URLSearchParams(p);
      n.set("month", m);
      return n;
    }, { replace: true });

  async function save(row: { category_id: number; budget_cents: number | null }, text: string): Promise<boolean> {
    const trimmed = text.trim();
    if (trimmed === "") {
      if (row.budget_cents === null) return true;
      const { error: err } = await api.DELETE("/api/budgets/{month}/{category_id}", {
        params: { path: { month, category_id: row.category_id }, query: sq },
      });
      if (err) return setError(errorText(err)), false;
    } else {
      const cents = parseDollarsToCents(trimmed);
      if (cents === null || cents < 0) return setError("A budget is an amount like 250 or 1,234.56"), false;
      if (cents === row.budget_cents) return true;
      const { error: err } = await api.PUT("/api/budgets/{month}/{category_id}", {
        params: { path: { month, category_id: row.category_id }, query: sq },
        body: { amount_cents: cents },
      });
      if (err) return setError(errorText(err)), false;
    }
    setError(null);
    reload();
    changed();
    return true;
  }

  /** A budget for money moved out of the group to one account (an allowance). */
  async function saveMoved(row: { account_id: number; budget_cents: number | null }, text: string): Promise<boolean> {
    if (!group) return false;
    const path = { month, account_id: row.account_id };
    const query = { group_id: group.id };
    const trimmed = text.trim();
    if (trimmed === "") {
      if (row.budget_cents === null) return true;
      const { error: err } = await api.DELETE("/api/budgets/{month}/moved/{account_id}", { params: { path, query } });
      if (err) return setError(errorText(err)), false;
    } else {
      const cents = parseDollarsToCents(trimmed);
      if (cents === null || cents < 0) return setError("A budget is an amount like 250 or 1,234.56"), false;
      if (cents === row.budget_cents) return true;
      const { error: err } = await api.PUT("/api/budgets/{month}/moved/{account_id}", { params: { path, query }, body: { amount_cents: cents } });
      if (err) return setError(errorText(err)), false;
    }
    setError(null);
    reload();
    changed();
    return true;
  }

  async function copyPrevious() {
    const { error: err } = await api.POST("/api/budgets/{month}/copy-previous", { params: { path: { month }, query: sq } });
    if (err) return setError(errorText(err)); // a reload would clear the message (BUG-0007)
    reload();
    changed();
  }

  const pace = paceFor(month);
  const rows = data?.rows ?? [];
  const byGroup = useMemo(() => {
    const out = new Map<number, { name: string; rows: Row[] }>();
    for (const r of data?.rows ?? []) {
      const g = out.get(r.group_id) ?? { name: r.group, rows: [] };
      g.rows.push(r);
      out.set(r.group_id, g);
    }
    return [...out.values()];
  }, [data]);
  const listed = new Set(rows.map((r) => r.category_id));
  const addable = groups.filter((g) => g.kind === "expense").flatMap((g) =>
    (g.categories ?? []).filter((c) => !c.archived && !listed.has(c.id)).map((c) => ({ id: c.id, label: `${g.name} › ${c.name}` })));
  const moved = data?.moved ?? [];
  const members = new Set(f.groups.find((g) => g.id === group?.id)?.account_ids ?? []);
  const movedListed = new Set(moved.map((r) => r.account_id));
  const movedAddable = group
    ? accounts.filter((a) => !members.has(a.id) && !movedListed.has(a.id)).map((a) => ({ id: a.id, label: a.name }))
    : [];
  const drillMoved = (accountId: number) => {
    const b = monthBounds(month);
    nav(gridUrl({ ...b, ...sq, kind: "spending", from: "budgets", moved_to_account_id: accountId }));
  };
  const drill = (categoryId: number | null) => {
    const b = monthBounds(month);
    nav(gridUrl({ ...b, ...sq, kind: "spending", from: "budgets",
      ...(categoryId === null ? { uncategorized: true } : { category_id: categoryId }) }));
  };

  return (
    <Page title="Budgets" context={`${monthLabel(month)}${month === thisMonth ? " · to date" : ""} · actuals = Spending`}
      actions={<span className="global-filters"><ScopePicker f={{ ...f, scope }} accounts={accounts} groupsOnly /></span>}>
      {error && <ErrorBox message={error} />}
      <section className="panel">
        <div className="panel-head">
          <span className="mono">
            <button onClick={() => setMonth(monthShift(month, -1))} aria-label="Previous month">←</button>{" "}
            <b>{monthLabel(month)}</b>{" "}
            <button onClick={() => setMonth(monthShift(month, 1))} aria-label="Next month">→</button>
            {month !== thisMonth && <> <button onClick={() => setMonth(thisMonth)}>This month</button></>}
          </span>
          <span>
            <button disabled={!data || data.copy_count === 0} onClick={() => void copyPrevious()}
              title="Adds last month's budgets to categories without one; never overwrites">
              Copy last month{data && data.copy_count > 0 && <span className="muted mono"> · copies {data.copy_count} budgets · {formatCents(data.copy_cents, { plus: false })}</span>}
            </button>
          </span>
        </div>
        <table className="grid">
          <thead>
            <tr><th>Category</th><th style={{ width: "34%" }}>Progress</th><th className="num">Spent USD</th>
              <th className="num">Budget</th><th className="num">Left / over</th><th /></tr>
          </thead>
          <tbody>
            {byGroup.map((g) => (
              <GroupRows key={g.name} month={month} name={g.name} rows={g.rows} pace={pace} focus={focus?.category_id ?? null}
                onSave={save} onDrill={drill} onFocus={(r) => setFocus(focus?.category_id === r.category_id ? null : r)} />
            ))}
            {group && (moved.length > 0 || movedAddable.length > 0) && (
              <MovedRows month={month} group={group.name} rows={moved} pace={pace} onSave={saveMoved} onDrill={drillMoved} />
            )}
            <tr className="muted">
              <td colSpan={2}>
                <span className="uncat">Uncategorized</span> <span className="muted">· always listed, can't be budgeted</span>
              </td>
              <td className="num mono">
                <a href="#" onClick={(e) => { e.preventDefault(); drill(null); }}>{formatCents(data?.uncategorized_cents ?? 0, { plus: false })}</a>
              </td>
              <td colSpan={3} />
            </tr>
          </tbody>
        </table>
        {rows.length === 0 && moved.length === 0 && (
          <div className="empty">No budgets for {monthLabel(month)} and nothing categorized was spent. Add one below{data?.copy_count ? " or copy last month" : ""}.</div>
        )}
        <div className="panel-foot mono grid-foot">
          <span>Budgeted {formatCents(data?.budgeted_cents ?? 0, { plus: false })}</span>
          <span>Spent in budgets {formatCents(data?.budgeted_spent_cents ?? 0, { plus: false })}</span>
          <span className={(data?.unbudgeted_cents ?? 0) > 0 ? "warn-text" : ""}>Unbudgeted {formatCents(data?.unbudgeted_cents ?? 0, { plus: false })}</span>
          <span>Uncategorized {formatCents(data?.uncategorized_cents ?? 0, { plus: false })}</span>
          <span>= Spending {formatCents(-(data?.total_spent_cents ?? 0))}</span>
        </div>
        {addable.length > 0 && <AddBudget options={addable} onAdd={(id, text) => save({ category_id: id, budget_cents: null }, text)} />}
        {movedAddable.length > 0 && (
          <AddBudget label="Budget money moved out to…" options={movedAddable}
            onAdd={(id, text) => saveMoved({ account_id: id, budget_cents: null }, text)} />
        )}
      </section>

      <section className="panel">
        <div className="panel-head">
          <span className="panel-title">Budget vs actual · 12 months{focus ? ` · ${focus.category}` : " · budgeted categories"}</span>
          {focus
            ? <button onClick={() => setFocus(null)}>All budgets</button>
            : <span className="mono muted">click a category's chart icon to see it alone</span>}
        </div>
        <div style={{ padding: "8px 12px" }}>
          <EChart option={budgetHistoryOption(history, tokens)} height={240}
            onClick={(p) => history[p.dataIndex] && setMonth(history[p.dataIndex].month)} />
        </div>
      </section>
    </Page>
  );
}

function GroupRows({ month, name, rows, pace, focus, onSave, onDrill, onFocus }: {
  /** Part of each amount field's key: an unsaved entry never carries into another month. */
  month: string;
  name: string;
  rows: Row[];
  pace: number | null;
  focus: number | null;
  onSave: (row: Row, text: string) => Promise<boolean>;
  onDrill: (categoryId: number) => void;
  onFocus: (row: Row) => void;
}) {
  // Spent and budget over the same rows: budgeted categories (unbudgeted spend is flagged per row).
  const spent = rows.reduce((n, r) => n + (r.budget_cents !== null ? r.spent_cents : 0), 0);
  const budget = rows.reduce((n, r) => n + (r.budget_cents ?? 0), 0);
  return (
    <>
      <tr className="group-row">
        <td colSpan={2}><b>{name}</b></td>
        <td className="num mono">{formatCents(spent, { plus: false })}</td>
        <td className="num mono muted">{formatCents(budget, { plus: false })}</td>
        <td colSpan={2} />
      </tr>
      {rows.map((r) => (
        <tr key={r.category_id} className={focus === r.category_id ? "selected" : ""}>
          <td style={{ paddingLeft: 24 }}>
            <a href="#" onClick={(e) => { e.preventDefault(); onDrill(r.category_id); }}>{r.category}</a>
            {r.archived && <span className="muted"> · archived</span>}
            {r.state === "unbudgeted" && <span className="badge warning" style={{ marginLeft: 8 }}>unbudgeted</span>}
          </td>
          <td>{r.budget_cents !== null && <BudgetBar spent={r.spent_cents} budget={r.budget_cents} pace={pace} />}</td>
          <td className="num mono">{formatCents(r.spent_cents, { plus: false })}</td>
          <td className="num">
            <AmountInput key={`${month}-${r.category_id}-${r.budget_cents}`} cents={r.budget_cents} onSave={(t) => onSave(r, t)} />
          </td>
          <td className={`num mono ${r.budget_cents !== null && r.spent_cents > r.budget_cents ? "neg" : "muted"}`}>
            {r.budget_cents === null ? "" : r.spent_cents > r.budget_cents
              ? `${formatCents(r.budget_cents - r.spent_cents)} over`
              : `${formatCents(r.budget_cents - r.spent_cents, { plus: false })} left`}
          </td>
          <td>
            <button title="Budget vs actual for this category" onClick={() => onFocus(r)}>▥</button>
            {r.budget_cents !== null && <button title="Remove this month's budget" onClick={() => void onSave(r, "")}>×</button>}
          </td>
        </tr>
      ))}
    </>
  );
}

/** ↵ or leaving the field saves; Esc reverts. Empty removes the budget. */
function AmountInput({ cents, onSave }: { cents: number | null; onSave: (text: string) => Promise<boolean> }) {
  const initial = cents === null ? "" : formatCents(cents, { plus: false });
  const [text, setText] = useState(initial);
  const commit = async () => {
    if (text.trim() === initial) return;
    if (!(await onSave(text))) setText(initial);
  };
  return (
    <input className="num mono budget-input" value={text} placeholder="add" aria-label="Budget amount"
      onChange={(e) => setText(e.target.value)}
      onBlur={() => void commit()}
      onKeyDown={(e) => {
        if (e.key === "Enter") e.currentTarget.blur();
        if (e.key === "Escape") {
          setText(initial);
          requestAnimationFrame(() => (e.target as HTMLInputElement).blur());
        }
      }} />
  );
}

function AddBudget({ options, onAdd, label = "Add a budget…" }: {
  options: { id: number; label: string }[];
  onAdd: (id: number, text: string) => Promise<boolean>;
  label?: string;
}) {
  const [id, setId] = useState<number | "">("");
  const [text, setText] = useState("");
  return (
    <div className="panel-foot">
      <span>
        <select value={id} onChange={(e) => setId(e.target.value ? Number(e.target.value) : "")}>
          <option value="">{label}</option>
          {options.map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}
        </select>{" "}
        <input className="num mono budget-input" placeholder="amount" value={text} onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && id !== "" && text.trim()) void onAdd(id, text).then((ok) => ok && (setId(""), setText("")));
          }} />{" "}
        <button disabled={id === "" || !text.trim()}
          onClick={() => id !== "" && void onAdd(id, text).then((ok) => ok && (setId(""), setText("")))}>Add</button>
      </span>
    </div>
  );
}

type MovedRow = components["schemas"]["MovedBudgetRowOut"];

/** Money moved out of the group, one row per destination account (FEAT-0016): an
 * allowance can carry a budget like a category. */
function MovedRows({ month, group, rows, pace, onSave, onDrill }: {
  month: string;
  group: string;
  rows: MovedRow[];
  pace: number | null;
  onSave: (row: MovedRow, text: string) => Promise<boolean>;
  onDrill: (accountId: number) => void;
}) {
  const spent = rows.reduce((n, r) => n + (r.budget_cents !== null ? r.spent_cents : 0), 0);
  const budget = rows.reduce((n, r) => n + (r.budget_cents ?? 0), 0);
  return (
    <>
      <tr className="group-row">
        <td colSpan={2}><b>Moved out of {group}</b> <span className="muted">· transfers to accounts outside the group</span></td>
        <td className="num mono">{formatCents(spent, { plus: false })}</td>
        <td className="num mono muted">{formatCents(budget, { plus: false })}</td>
        <td colSpan={2} />
      </tr>
      {rows.map((r) => (
        <tr key={r.account_id}>
          <td style={{ paddingLeft: 24 }}>
            <a href="#" onClick={(e) => { e.preventDefault(); onDrill(r.account_id); }}>→ {r.account}</a>
            {r.state === "unbudgeted" && <span className="badge warning" style={{ marginLeft: 8 }}>unbudgeted</span>}
          </td>
          <td>{r.budget_cents !== null && <BudgetBar spent={r.spent_cents} budget={r.budget_cents} pace={pace} />}</td>
          <td className="num mono">{formatCents(r.spent_cents, { plus: false })}</td>
          <td className="num">
            <AmountInput key={`${month}-m${r.account_id}-${r.budget_cents}`} cents={r.budget_cents} onSave={(t) => onSave(r, t)} />
          </td>
          <td className={`num mono ${r.budget_cents !== null && r.spent_cents > r.budget_cents ? "neg" : "muted"}`}>
            {r.budget_cents === null ? "" : r.spent_cents > r.budget_cents
              ? `${formatCents(r.budget_cents - r.spent_cents)} over`
              : `${formatCents(r.budget_cents - r.spent_cents, { plus: false })} left`}
          </td>
          <td>{r.budget_cents !== null && <button title="Remove this month's budget" onClick={() => void onSave(r, "")}>×</button>}</td>
        </tr>
      ))}
    </>
  );
}
