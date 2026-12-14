import { useCallback, useEffect, useState } from "react";
import { api, errorText } from "../../api/client";
import type { components } from "../../api/schema";
import ErrorBox from "../../components/ErrorBox";
import UndoBar from "../../components/UndoBar";
import { accountLabel } from "../../lib/accounts";
import { pendingRows, undoAfterRestore, type PendingUndo } from "../../lib/pending";
import { fromField, notifyLabelsChanged } from "../../lib/review";
import { formatCents, formatDate } from "../../lib/money";

type Row = components["schemas"]["PendingRowOut"];

/** Tell ReviewPage (tab count) that the pending list changed. */
const changed = () => window.dispatchEvent(new Event("ledger:pending-changed"));

/**
 * Review › Pending (DESIGN.md §8, FEAT-0012): pending charges that a newer import proved
 * never posted. Dismiss hides a row everywhere (undoable); Keep waiting hides it until the
 * next import that still doesn't confirm it. Pending rows are never in totals.
 */
export default function PendingTab() {
  const [rows, setRows] = useState<Row[]>([]);
  const [dismissed, setDismissed] = useState<Row[]>([]);
  const [sel, setSel] = useState<Set<number>>(new Set());
  const [undo, setUndo] = useState<PendingUndo | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    const [{ data, error: err }, gone] = await Promise.all([
      api.GET("/api/review/pending"),
      api.GET("/api/review/pending/dismissed"),
    ]);
    if (data) {
      setRows(data);
      setSel((s) => new Set([...s].filter((id) => data.some((r) => r.id === id))));
    }
    if (gone.data) setDismissed(gone.data);
    const failed = err ?? gone.error;
    setError(failed ? errorText(failed) : null);
  }, []);
  useEffect(() => {
    void load();
  }, [load]);

  async function act(kind: "dismiss" | "keep" | "restore", ids: number[]) {
    if (!ids.length) return;
    setBusy(true);
    const { error: err } = await api.POST(`/api/review/pending/${kind}`, { body: { ids } });
    setBusy(false);
    if (err) return setError(errorText(err));
    const n = pendingRows(ids.length);
    // Keep waiting leaves an earlier dismiss undoable; Restore consumes only what it restored.
    if (kind === "dismiss") setUndo({ ids, text: `Dismissed ${n}` });
    else if (kind === "restore") setUndo((u) => undoAfterRestore(u, ids));
    setSel(new Set());
    await load();
    changed();
    // Dismissed rows leave the review progress too (header, Groups badge, Dashboard).
    if (kind !== "keep") notifyLabelsChanged();
  }

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (fromField(e)) return; // e.g. typing in the command palette
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z" && undo && !busy) {
        e.preventDefault();
        void act("restore", undo.ids);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  const toggle = (id: number) =>
    setSel((s) => {
      const n = new Set(s);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });
  const ids = [...sel];
  const total = rows.reduce((n, r) => n + r.amount_cents, 0);

  return (
    <>
      {error && <ErrorBox message={error} />}
      {undo && (
        <UndoBar busy={busy} onUndo={() => void act("restore", undo.ids)} onDismiss={() => setUndo(null)}>
          {undo.text}
        </UndoBar>
      )}
      <section className="panel">
        <div className="panel-head">
          <span className="panel-title">Pending charges that never posted</span>
          <span>
            <button disabled={busy || !ids.length} onClick={() => void act("keep", ids)}
              title="Hide until the next import that still doesn't confirm them">Keep waiting</button>{" "}
            <button disabled={busy || !ids.length} onClick={() => void act("dismiss", ids)}
              title="Drop from history (undoable)">Dismiss {ids.length ? ids.length : ""}</button>
          </span>
        </div>
        {rows.length ? (
          <table className="grid">
            <thead>
              <tr>
                <th style={{ width: 28 }}>
                  <input type="checkbox" aria-label="Select all" checked={sel.size === rows.length}
                    onChange={(e) => setSel(e.target.checked ? new Set(rows.map((r) => r.id)) : new Set())} />
                </th>
                <th>Date</th><th>Account</th><th>Description</th><th className="num">Amount USD</th>
                <th className="num">Age</th><th />
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id} className={sel.has(r.id) ? "selected" : ""}>
                  <td><input type="checkbox" aria-label="Select" checked={sel.has(r.id)} onChange={() => toggle(r.id)} /></td>
                  <td className="mono">{formatDate(r.posted_date)}</td>
                  <td className="acct-cell">{accountLabel({ kind: r.account_kind, last4: r.account_last4, name: r.account_name })}</td>
                  <td className="mono desc">
                    <span className="badge pending" style={{ marginRight: 6 }}>◌ Pending</span>{r.raw_description}
                  </td>
                  <td className="num mono muted">{formatCents(r.amount_cents)}</td>
                  <td className={`num mono ${r.age_days > 7 ? "warn-text" : "muted"}`}>{r.age_days} d</td>
                  <td style={{ whiteSpace: "nowrap" }}>
                    <button disabled={busy} onClick={() => void act("keep", [r.id])}>Keep waiting</button>{" "}
                    <button disabled={busy} onClick={() => void act("dismiss", [r.id])}>Dismiss</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <div className="empty">No pending charges are stuck. Every pending row either posted or is still within its window.</div>
        )}
        <div className="panel-foot mono muted">
          <span>{rows.length} rows · {formatCents(total)} · pending is never in totals</span>
        </div>
      </section>
      {dismissed.length > 0 && (
        <section className="panel">
          <div className="panel-head">
            <span className="panel-title">Recently dismissed</span>
            <span className="mono muted">hidden everywhere · restore to bring one back</span>
          </div>
          <table className="grid">
            <tbody>
              {dismissed.map((r) => (
                <tr key={r.id} className="muted">
                  <td className="mono">{formatDate(r.posted_date)}</td>
                  <td className="acct-cell">{accountLabel({ kind: r.account_kind, last4: r.account_last4, name: r.account_name })}</td>
                  <td className="mono desc">{r.raw_description}</td>
                  <td className="num mono">{formatCents(r.amount_cents)}</td>
                  <td className="mono">{r.dismissed_at ? `dismissed ${formatDate(r.dismissed_at.slice(0, 10))}` : ""}</td>
                  <td><button disabled={busy} onClick={() => void act("restore", [r.id])}>Restore</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
    </>
  );
}
