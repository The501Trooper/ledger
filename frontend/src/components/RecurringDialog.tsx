import { useState } from "react";
import { api, errorText, type Account } from "../api/client";
import type { components } from "../api/schema";
import { accountOption } from "../lib/accounts";
import { formatCents } from "../lib/money";
import Dialog from "./Dialog";
import { amountPatch, cadenceLabel, signedCents, type AmountFields } from "../lib/recurring";

type Series = components["schemas"]["RecurringSeriesOut"];
type Kind = "income" | "charge";
const CADENCES = ["weekly", "biweekly", "semimonthly", "monthly", "quarterly", "yearly"] as const;
const size = (c: number) => formatCents(Math.abs(c), { plus: false });

/**
 * Edit a recurring series, or add one by hand (FEAT-0009). The amount is exact or a range
 * (a variable bill like gas); edits are kept through re-detection, and Reset brings back
 * what detection found.
 */
export default function RecurringDialog({ series, accounts, onClose, onSaved }: {
  series?: Series; // none: add a new item by hand
  accounts: Account[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const s = series;
  const [kind, setKind] = useState<Kind>(s?.kind === "income" ? "income" : "charge");
  const [name, setName] = useState("");
  const [accountId, setAccountId] = useState<number | "">(accounts.find((a) => a.kind !== "external")?.id ?? "");
  const [ranged, setRanged] = useState(!!s && s.min_cents !== s.max_cents);
  const [amount, setAmount] = useState(s ? size(s.expected_cents) : "");
  // The range, smaller amount first ("80 to 95"), whatever the sign.
  const [r1, r2] = [s?.min_cents ?? 0, s?.max_cents ?? 0].sort((a, b) => Math.abs(a) - Math.abs(b));
  const [low, setLow] = useState(s ? size(r1) : "");
  const [high, setHigh] = useState(s ? size(r2) : "");
  const [cadence, setCadence] = useState<string>(s?.cadence ?? "monthly");
  const [next, setNext] = useState(s?.next_expected_date ?? "");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // What the amount fields opened with: an unchanged amount isn't sent as an edit.
  const [initial] = useState<AmountFields>({ ranged, amount, low, high });

  async function save() {
    // A new item always sends its amount; an edit only what changed.
    const cur = { ranged, amount, low, high };
    const amounts = amountPatch(s ? initial : { ranged: !ranged, amount: "", low: "", high: "" }, cur, kind);
    if (amounts === null) return setError("Enter amounts like 95 or 1,234.56");
    if (!s && !ranged && signedCents(amount, kind) === null) return setError("Enter an amount like 95 or 1,234.56");
    if (!next) return setError("Choose the next date");
    setBusy(true);
    const res = s
      ? await api.PATCH("/api/recurring/{series_id}", {
        params: { path: { series_id: s.id } },
        body: {
          ...amounts,
          cadence: cadence === s.detected_cadence ? null : cadence,
          next_date: next === s.detected_next ? null : next,
        },
      })
      : await api.POST("/api/recurring", {
        body: { name: name.trim(), account_id: Number(accountId), cadence, next_date: next, ...amounts },
      });
    setBusy(false);
    if (res.error) return setError(errorText(res.error));
    onSaved();
  }

  async function reset() {
    if (!s) return;
    setBusy(true);
    const { error: err } = await api.POST("/api/recurring/{series_id}/reset", { params: { path: { series_id: s.id } } });
    setBusy(false);
    if (err) return setError(errorText(err));
    onSaved();
  }

  return (
    <Dialog title={s ? `Edit ${s.name}` : "Add recurring item"} onClose={onClose}>
      <div className="detail-body form-grid">
        {!s && (
          <>
            <label>Name <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Paycheck, Allowance…" /></label>
            <label>Account
              <select value={accountId} onChange={(e) => setAccountId(e.target.value ? Number(e.target.value) : "")}>
                {accounts.filter((a) => a.kind !== "external").map((a) => <option key={a.id} value={a.id}>{accountOption(a)}</option>)}
              </select>
            </label>
          </>
        )}
        <label>Type
          <select value={kind} disabled={!!s} onChange={(e) => setKind(e.target.value as Kind)}>
            <option value="charge">Charge (money out)</option>
            <option value="income">Income (money in)</option>
          </select>
        </label>
        <label>Amount
          <select value={ranged ? "range" : "exact"} onChange={(e) => setRanged(e.target.value === "range")}>
            <option value="exact">Exact</option>
            <option value="range">A range (varies, like a gas bill)</option>
          </select>
        </label>
        {ranged ? (
          <span className="toolbar">
            <label>From <input className="num mono budget-input" value={low} onChange={(e) => setLow(e.target.value)} /></label>
            <label>to <input className="num mono budget-input" value={high} onChange={(e) => setHigh(e.target.value)} /></label>
            <label>Typical <input className="num mono budget-input" value={amount} placeholder="midpoint" onChange={(e) => setAmount(e.target.value)} /></label>
          </span>
        ) : (
          <label>USD <input className="num mono budget-input" value={amount} onChange={(e) => setAmount(e.target.value)} /></label>
        )}
        <label>How often
          <select value={cadence} onChange={(e) => setCadence(e.target.value)}>
            {CADENCES.map((c) => <option key={c} value={c}>{cadenceLabel(c)}</option>)}
          </select>
        </label>
        <label>Next date <input type="date" value={next} onChange={(e) => setNext(e.target.value)} /></label>
        {s && s.source === "detected" && (
          <span className="muted mono">
            Detected: {formatCents(s.detected_cents ?? 0)} · {cadenceLabel(s.detected_cadence ?? "")} · next {s.detected_next}
          </span>
        )}
        {error && <span className="warn-text">! {error}</span>}
      </div>
      <div className="actions-row">
        {s?.overridden && s.source === "detected" && (
          <button disabled={busy} onClick={() => void reset()} title="Use what detection found">Reset to detected</button>
        )}
        <button onClick={onClose}>Cancel <span className="kbd">esc</span></button>
        <button className="primary" disabled={busy || (!s && (!name.trim() || accountId === ""))} onClick={() => void save()}>
          {s ? "Save" : "Add"}
        </button>
      </div>
    </Dialog>
  );
}
