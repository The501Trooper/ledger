import { useState } from "react";
import { api, errorText, type Transaction } from "../api/client";
import { formatCents } from "../lib/money";
import { remaining, toParts, toRows, type Part, type PartRow } from "../lib/splits";
import Dialog from "./Dialog";
import { CategoryPicker } from "./LabelPickers";

/**
 * Split a charge into parts with their own amount, category and note (FEAT-0007). Save is
 * enabled once the parts add up to the charge exactly. `onSaved` gets the parts before
 * the change (null = it wasn't split), so the Grid can undo it.
 */
export default function SplitDialog({ txn, onClose, onSaved }: {
  txn: Transaction;
  onClose: () => void;
  onSaved: (before: Part[] | null, action: "split" | "unsplit") => void;
}) {
  const before = txn.splits?.length ? (txn.splits as Part[]) : null;
  const [rows, setRows] = useState<PartRow[]>(
    before ? toRows(before) : [
      { amount: "", category_id: txn.category_id ?? null, note: "" },
      { amount: "", category_id: null, note: "" },
    ],
  );
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const total = txn.amount_cents;
  const left = remaining(total, rows);
  const check = toParts(total, rows);
  const set = (i: number, patch: Partial<PartRow>) => setRows((rs) => rs.map((r, j) => (j === i ? { ...r, ...patch } : r)));

  async function save() {
    if (!check.parts) return;
    setBusy(true);
    const { error: err } = await api.PUT("/api/transactions/{txn_id}/splits", {
      params: { path: { txn_id: txn.id } }, body: { parts: check.parts },
    });
    setBusy(false);
    if (err) return setError(errorText(err));
    onSaved(before, "split");
  }

  async function unsplit() {
    setBusy(true);
    const { error: err } = await api.DELETE("/api/transactions/{txn_id}/splits", { params: { path: { txn_id: txn.id } } });
    setBusy(false);
    if (err) return setError(errorText(err));
    onSaved(before, "unsplit");
  }

  return (
    <Dialog title={`Split ${formatCents(total)} · ${txn.raw_description}`} onClose={onClose}>
      <div className="detail-body">
        <table className="grid">
          <thead><tr><th className="num">USD</th><th>Category</th><th>Note</th><th /></tr></thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i}>
                <td><input className="num mono budget-input" aria-label={`Part ${i + 1} amount`} value={r.amount}
                  autoFocus={i === 0} onChange={(e) => set(i, { amount: e.target.value })} /></td>
                <td><CategoryPicker value={r.category_id} onChange={(v) => set(i, { category_id: v })} onError={setError} /></td>
                <td><input aria-label={`Part ${i + 1} note`} value={r.note} maxLength={200} onChange={(e) => set(i, { note: e.target.value })} /></td>
                <td>{rows.length > 2 && <button aria-label="Remove part" onClick={() => setRows((rs) => rs.filter((_, j) => j !== i))}>×</button>}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <div className="toolbar">
          <button onClick={() => setRows((rs) => [...rs, { amount: left && Math.sign(left) === Math.sign(total) ? formatCents(Math.abs(left), { plus: false }) : "", category_id: null, note: "" }])}>
            Add part
          </button>
          <span className={`mono ${left === 0 ? "pos" : "warn-text"}`}>
            {left === 0 ? "adds up" : check.error}
          </span>
        </div>
        {error && <div className="warn-text">! {error}</div>}
      </div>
      <div className="actions-row">
        {before && <button disabled={busy} onClick={() => void unsplit()} title="Back to one category (the largest part's)">Unsplit</button>}
        <button onClick={onClose}>Cancel <span className="kbd">esc</span></button>
        <button className="primary" disabled={busy || !check.parts} onClick={() => void save()}>Save split</button>
      </div>
    </Dialog>
  );
}
