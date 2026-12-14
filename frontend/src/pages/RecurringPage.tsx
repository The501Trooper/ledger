import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api, errorText } from "../api/client";
import type { components } from "../api/schema";
import ErrorBox from "../components/ErrorBox";
import RecurringDialog from "../components/RecurringDialog";
import Page from "../components/Page";
import { formatCents, formatDate } from "../lib/money";
import { useAccounts } from "../lib/filters";
import { amountText, cadenceLabel, flagsFor, splitByKind } from "../lib/recurring";

type List = components["schemas"]["RecurringListOut"];
type Series = components["schemas"]["RecurringSeriesOut"];
type Txn = components["schemas"]["TransactionOut"];
type State = Series["state"];

/** Tell the nav ("n late") that series changed. */
const changed = () => window.dispatchEvent(new Event("ledger:recurring-changed"));
const typing = (t: EventTarget | null) =>
  t instanceof HTMLElement && (t.isContentEditable || ["INPUT", "SELECT", "TEXTAREA"].includes(t.tagName));

/**
 * Recurring (DESIGN.md §8, plan M7): detected series first, then confirmed; dismissed
 * behind a toggle. J/K (or ↑/↓) select, Y confirms, N dismisses, ↵ opens the charges.
 * Totals are for confirmed series only.
 */
export default function RecurringPage() {
  const [data, setData] = useState<List | null>(null);
  const [showDismissed, setShowDismissed] = useState(false);
  const [sel, setSel] = useState(0);
  const [open, setOpen] = useState<number | null>(null);
  // Keyed by series, so another series never shows these charges and a reload doesn't blank them.
  const [members, setMembers] = useState<{ id: number; rows: Txn[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // FEAT-0009: the edit / add dialog ("new" = add an item by hand), and a delete to confirm.
  const [editing, setEditing] = useState<Series | "new" | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<number | null>(null);
  const accounts = useAccounts();
  const ownEvent = useRef(false);
  const notify = useCallback(() => {
    ownEvent.current = true;
    changed();
  }, []);

  const load = useCallback(async () => {
    const { data: d, error: err } = await api.GET("/api/recurring");
    if (d) setData(d);
    setError(err ? errorText(err) : null);
  }, []);
  useEffect(() => {
    void load();
    // Re-detect from the command palette (or an import) changes the list (BUG-0012). This
    // page's own changes have already reloaded, so it skips its own event.
    const onChange = () => {
      if (ownEvent.current) ownEvent.current = false;
      else void load();
    };
    window.addEventListener("ledger:recurring-changed", onChange);
    return () => window.removeEventListener("ledger:recurring-changed", onChange);
  }, [load]);

  // Income first, then charges, each in the server's order (FEAT-0009).
  const shown = (data?.series ?? []).filter((s) => showDismissed || s.state !== "dismissed");
  const { income, charges } = splitByKind(shown);
  const rows = [...income, ...charges];
  const current = rows[Math.min(sel, rows.length - 1)];

  const setState = useCallback(async (s: Series, state: State) => {
    setBusy(true); // Y then N before the reload must not hit the same row (BUG-0008)
    const { error: err } = await api.POST("/api/recurring/{series_id}/state", {
      params: { path: { series_id: s.id } }, body: { state },
    });
    if (err) {
      setBusy(false);
      return setError(errorText(err));
    }
    await load();
    setBusy(false);
    notify();
  }, [load, notify]);

  useEffect(() => {
    if (open === null) return;
    let live = true;
    void api.GET("/api/recurring/{series_id}", { params: { path: { series_id: open } } }).then(({ data: d }) => {
      if (live) setMembers({ id: open, rows: d?.members ?? [] });
    });
    return () => {
      live = false;
    };
  }, [open, data]);  // `data` changes after Re-detect: refresh the open panel

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (typing(e.target) || e.metaKey || e.ctrlKey || e.altKey || !rows.length || busy || editing !== null) return;
      // Enter on a focused button or link does its own thing (BUG-0008).
      if (e.key === "Enter" && e.target instanceof HTMLElement && e.target.closest("button, a")) return;
      const k = e.key.toLowerCase();
      if (k === "j" || e.key === "ArrowDown") setSel((i) => Math.min(i + 1, rows.length - 1));
      else if (k === "k" || e.key === "ArrowUp") setSel((i) => Math.max(i - 1, 0));
      else if (k === "y" && current) void setState(current, "confirmed");
      else if (k === "n" && current) void setState(current, "dismissed");
      else if (e.key === "Enter" && current) setOpen(open === current.id ? null : current.id);
      else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [rows.length, current, open, setState, busy, editing]);

  async function removeManual(s: Series) {
    if (confirmDelete !== s.id) return setConfirmDelete(s.id);
    setConfirmDelete(null);
    const { error: err } = await api.DELETE("/api/recurring/{series_id}", { params: { path: { series_id: s.id } } });
    if (err) return setError(errorText(err));
    await load();
    notify();
  }

  async function redetect() {
    setBusy(true);
    const { error: err } = await api.POST("/api/recurring/detect");
    setBusy(false);
    if (err) return setError(errorText(err));
    await load();
    notify();
  }

  const counts = data?.counts ?? {};
  return (
    <Page title="Recurring"
      context={`${counts.detected ?? 0} to review · ${counts.confirmed ?? 0} confirmed · ${counts.dismissed ?? 0} dismissed`}
      actions={<>
        <button onClick={() => setEditing("new")}>Add recurring item</button>{" "}
        <button disabled={busy} onClick={() => void redetect()}>{busy ? "Detecting…" : "Re-detect"}</button>
      </>}>
      {error && <ErrorBox message={error} />}
      <section className="panel">
        <div className="panel-head">
          <span className="mono muted">J/K select · Y confirm · N dismiss · ↵ charges</span>
          <button onClick={() => setShowDismissed(!showDismissed)}>
            {showDismissed ? "Hide" : "Show"} dismissed ({counts.dismissed ?? 0})
          </button>
        </div>
        <table className="grid">
          <thead>
            <tr>
              <th>Payee</th><th>Cadence</th><th className="num">Typical USD</th><th className="num">Annual cost</th>
              <th>Last</th><th>Next expected</th><th>Flags</th><th>State</th><th />
            </tr>
          </thead>
          <tbody>
            {rows.map((s, i) => (
              <Fragment key={s.id}>
                {(i === 0 || (i === income.length && income.length > 0)) && (
                  <tr className="group-row">
                    <td colSpan={9}><b>{s.kind === "income" ? "Income" : "Charges"}</b></td>
                  </tr>
                )}
                <tr className={`selectable ${i === sel ? "selected" : ""} ${s.state === "dismissed" || s.ended ? "muted" : ""}`}
                  onClick={() => { setSel(i); setOpen(open === s.id ? null : s.id); }}>
                  <td className={s.payee_id === null ? "mono" : ""}>{s.name}</td>
                  <td>{cadenceLabel(s.cadence)} <span className="muted mono">×{s.count}</span></td>
                  <td className="num mono" title={s.expected_cents !== s.typical_cents ? `latest ${formatCents(s.expected_cents)}` : undefined}>
                    {s.min_cents !== s.max_cents || s.overridden || s.source === "manual" ? amountText(s) : formatCents(s.typical_cents)}
                  </td>
                  <td className="num mono">{formatCents(s.annual_cents)}</td>
                  <td className="mono">{formatDate(s.last_date)}</td>
                  <td className="mono">{s.missed || s.ended ? <span className="muted">—</span> : formatDate(s.next_expected_date)}</td>
                  <td>
                    {s.source === "manual" && <span className="badge neutral" style={{ marginRight: 4 }}>manual</span>}
                    {s.overridden && <span className="badge neutral" style={{ marginRight: 4 }} title="You edited this; Reset in Edit">edited</span>}
                    {flagsFor(s).map((f) => (
                      <span key={f.text} className={`badge ${f.tone === "neg" ? "negative" : f.tone === "muted" ? "neutral" : "warning"}`} style={{ marginRight: 4 }}
                        title={f.text.includes("price") ? `${formatCents(s.price_change_from ?? 0)} → ${formatCents(s.price_change_to ?? 0)}` : undefined}>
                        {f.text}
                      </span>
                    ))}
                  </td>
                  <td className={s.state === "confirmed" ? "pos" : "muted"}>{s.state[0].toUpperCase() + s.state.slice(1)}</td>
                  <td onClick={(e) => e.stopPropagation()} style={{ whiteSpace: "nowrap" }}>
                    {s.state !== "confirmed" && <button title="Confirm (Y)" aria-label="Confirm" disabled={busy} onClick={() => void setState(s, "confirmed")}>✓</button>}{" "}
                    {s.state !== "dismissed" && <button title="Dismiss (N)" aria-label="Dismiss" disabled={busy} onClick={() => void setState(s, "dismissed")}>✕</button>}
                    {s.state === "dismissed" && <button title="Back to review" aria-label="Restore" disabled={busy} onClick={() => void setState(s, "detected")}>↺</button>}{" "}
                    <button title="Edit amount, range, cadence or next date" aria-label="Edit" disabled={busy} onClick={() => setEditing(s)}>✎</button>
                    {s.source === "manual" && (
                      <button className="danger" disabled={busy} onClick={() => void removeManual(s)}
                        onBlur={() => setConfirmDelete((c) => (c === s.id ? null : c))}>
                        {confirmDelete === s.id ? "Delete?" : "Delete"}
                      </button>
                    )}
                  </td>
                </tr>
                {open === s.id && (
                  <tr>
                    <td colSpan={9} style={{ background: "var(--surface-2)" }}>
                      <table className="grid">
                        <tbody>
                          {(members?.id === s.id ? members.rows : []).slice(0, 12).map((t) => (
                            <tr key={t.id}>
                              <td className="mono">{formatDate(t.posted_date)}</td>
                              <td className="mono desc">{t.raw_description}</td>
                              <td className="num mono neg">{formatCents(t.amount_cents)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                      <Link to={`/review/grid?recurring_series_id=${s.id}&from=recurring`} className="mono">
                        all {s.count} charges in the Grid →
                      </Link>
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
        {rows.length === 0 && (
          <div className="empty">No recurring charges detected yet. They appear after an import with at least three regular charges.</div>
        )}
        <div className="panel-foot mono grid-foot">
          <span>Confirmed only</span>
          <span>Monthly equivalent {formatCents(data?.confirmed_monthly_cents ?? 0)}</span>
          <span>Annual cost {formatCents(data?.confirmed_annual_cents ?? 0)}</span>
          <span>Income monthly {formatCents(data?.confirmed_income_monthly_cents ?? 0)}</span>
        </div>
      </section>
      {editing !== null && (
        <RecurringDialog series={editing === "new" ? undefined : editing} accounts={accounts}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            void load().then(notify);
          }} />
      )}
    </Page>
  );
}
