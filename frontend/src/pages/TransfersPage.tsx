import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  api, errorText, type Account, type Transaction, type TransferMethod, type TransferRecord,
  type Unpaired,
} from "../api/client";
import ErrorBox from "../components/ErrorBox";
import TransferPatterns from "../components/TransferPatterns";
import { accountLabel, accountOption } from "../lib/accounts";
import { formatCents, formatTransfer, signClass } from "../lib/money";

const METHODS: { value: TransferMethod | "all"; label: string }[] = [
  { value: "all", label: "All" },
  { value: "txn_id", label: "Shared ref" },
  { value: "amount_date", label: "Amount + date" },
  { value: "external", label: "External" },
  { value: "manual", label: "Manual" },
  { value: "loan", label: "Loan" },
];

/** Tell the nav its unpaired count may have changed. */
export function notifyTransfersChanged() {
  window.dispatchEvent(new Event("ledger:transfers-changed"));
}

export default function TransfersPage() {
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [unpaired, setUnpaired] = useState<Unpaired[]>([]);
  const [linked, setLinked] = useState<TransferRecord[]>([]);
  const [selected, setSelected] = useState(0);
  // After an action, keep the cursor by id (BUG-0003): on the same row if it is still
  // listed (Undo, unlink, rematch), else on the row that was next, else the last row.
  const follow = useRef<{ cur: number | null; next: number | null } | null>(null);
  const externalRef = useRef<HTMLSelectElement>(null);
  const [method, setMethod] = useState<TransferMethod | "all">("all");
  const [external, setExternal] = useState<number | "">("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [dismissed, setDismissed] = useState<Transaction[]>([]);
  const [lastDismissed, setLastDismissed] = useState<Transaction | null>(null);

  const load = useCallback(async () => {
    const [a, u, l, d] = await Promise.all([
      api.GET("/api/accounts"), api.GET("/api/transfers/unpaired"), api.GET("/api/transfers"),
      api.GET("/api/transfers/dismissed"),
    ]);
    if (a.data) setAccounts(a.data);
    if (d.data) setDismissed(d.data);
    if (u.data) {
      const list = u.data;
      setUnpaired(list);
      if (follow.current !== null) {
        const { cur, next } = follow.current;
        const at = (id: number | null) => (id === null ? -1 : list.findIndex((x) => x.txn.id === id));
        const i = at(cur) >= 0 ? at(cur) : at(next);
        setSelected((s) => (i >= 0 ? i : Math.max(0, Math.min(s, list.length - 1))));
        follow.current = null;
      }
    }
    if (l.data) setLinked(l.data);
    const err = a.error ?? u.error ?? l.error ?? d.error;
    setError(err ? errorText(err) : null);
    notifyTransfersChanged();
  }, []);
  useEffect(() => {
    void load();
  }, [load]);

  const byId = useMemo(() => new Map(accounts.map((a) => [a.id, a])), [accounts]);
  const externals = accounts.filter((a) => a.kind === "external" || a.kind === "liability");
  const current = unpaired[Math.min(selected, unpaired.length - 1)];
  const unpairedSum = unpaired.reduce((n, u) => n + u.txn.amount_cents, 0);
  const shown = method === "all" ? linked : linked.filter((t) => t.method === method);

  /** Run an action, then reload. Stays busy until the reload lands. Returns success. */
  const act = useCallback(async (fn: () => Promise<{ error?: unknown }>): Promise<boolean> => {
    const at = Math.min(selected, unpaired.length - 1);
    follow.current = { cur: unpaired[at]?.txn.id ?? null, next: unpaired[at + 1]?.txn.id ?? null };
    setBusy(true);
    try {
      const { error } = await fn();
      if (error) {
        setError(errorText(error));
        return false;
      }
      await load();
      return true;
    } finally {
      setBusy(false);
    }
  }, [load, selected, unpaired]);

  const link = useCallback((txn: Transaction, counterpart: Transaction) =>
    act(() => api.POST("/api/transfers", { body: { txn_id: txn.id, counterpart_id: counterpart.id } })), [act]);
  const markExternal = useCallback((txn: Transaction, accountId: number) =>
    act(() => api.POST("/api/transfers", { body: { txn_id: txn.id, external_account_id: accountId } })), [act]);
  const setNotTransfer = useCallback((txn: Transaction, value: boolean) =>
    act(() => api.PUT("/api/transactions/{txn_id}/not-transfer", {
      params: { path: { txn_id: txn.id } }, body: { value },
    })), [act]);
  // "Not a transfer" is undoable right away (Ctrl/⌘Z) and restorable from the Dismissed list.
  const notTransfer = useCallback(async (txn: Transaction) => {
    if (await setNotTransfer(txn, true)) setLastDismissed(txn);
  }, [setNotTransfer]);
  const restore = useCallback(async (txn: Transaction) => {
    if (await setNotTransfer(txn, false)) setLastDismissed((d) => (d?.id === txn.id ? null : d));
  }, [setNotTransfer]);
  const unlink = (id: number) =>
    act(() => api.DELETE("/api/transfers/{transfer_id}", { params: { path: { transfer_id: id } } }));
  const rematch = () => act(() => api.POST("/api/transfers/rematch"));

  // Keyboard: ↑↓ / J K move, L link the top suggestion, N not a transfer (DESIGN.md §7).
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      const tag = (e.target as HTMLElement).tagName;
      if (["INPUT", "SELECT", "TEXTAREA"].includes(tag) || busy) return;
      const k = e.key.toLowerCase();
      if ((e.ctrlKey || e.metaKey) && k === "z" && lastDismissed) {
        e.preventDefault();
        void restore(lastDismissed);
        return;
      }
      if (e.ctrlKey || e.metaKey) return;
      if (k === "arrowdown" || k === "j") setSelected((s) => Math.min(s + 1, unpaired.length - 1));
      else if (k === "arrowup" || k === "k") setSelected((s) => Math.max(s - 1, 0));
      // L takes the top suggestion, never a pair the owner unlinked before (BUG-0015).
      else if (k === "l" && current?.suggestions[0] && !current.suggestions[0].unlinked) void link(current.txn, current.suggestions[0].txn);
      else if (k === "n" && current) void notTransfer(current.txn);
      else if (k === "x" && current) {
        // X: mark external with the chosen account, or pick one first (DESIGN.md §8).
        if (external !== "") void markExternal(current.txn, external);
        else externalRef.current?.focus();
      } else return;
      e.preventDefault();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [busy, current, external, lastDismissed, link, markExternal, notTransfer, restore, unpaired.length]);

  const acct = (id: number) => accountLabel(byId.get(id));

  return (
    <>
      <div className="tab-toolbar">
        <span className="mono muted">{linked.length} linked · {unpaired.length} unpaired</span>
        <button disabled={busy} onClick={() => void rematch()}>Rematch</button>
      </div>
      {error && <ErrorBox message={error} />}
      {lastDismissed && (
        <div className="callout">
          <span>
            Marked <span className="mono">{lastDismissed.raw_description}</span> ({formatCents(lastDismissed.amount_cents)}) as not a transfer
          </span>
          <button disabled={busy} onClick={() => void restore(lastDismissed)}>Undo <span className="kbd">Ctrl Z</span></button>
        </div>
      )}
      <div className="split">
        <section className="panel">
          <div className="panel-head">
            <span className="panel-title">Unpaired transfer-like rows</span>
            <span className="mono muted">↑↓ move · L link · N not a transfer</span>
          </div>
          {unpaired.length === 0 ? (
            <div className="empty">Every transfer-like row is linked or dismissed.</div>
          ) : (
            <div className="scroll">
              <table className="grid">
                <thead><tr><th>Date</th><th>Acct</th><th>Description</th><th className="num">USD</th></tr></thead>
                <tbody>
                  {unpaired.map((u, i) => (
                    <tr key={u.txn.id} className={`selectable ${u === current ? "selected" : ""}`}
                      onClick={() => setSelected(i)}>
                      <td className="mono">{u.txn.posted_date}</td>
                      <td className="mono">{acct(u.txn.account_id)}</td>
                      <td className="mono desc" title={u.txn.raw_description}>{u.txn.raw_description}</td>
                      <td className={`num mono ${signClass(u.txn.amount_cents)}`}>{formatCents(u.txn.amount_cents)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <div className="panel-foot mono">
            <span>{unpaired.length} unpaired</span>
            <span>sum {formatCents(unpairedSum)} · not in totals until linked or dismissed</span>
          </div>
        </section>

        <section className="panel">
          <div className="panel-head">
            <span className="panel-title">Counterparts</span>
            {current && <span className="mono muted">{acct(current.txn.account_id)} · {formatCents(current.txn.amount_cents)}</span>}
          </div>
          {!current ? (
            <div className="empty">Nothing selected.</div>
          ) : current.suggestions.length === 0 ? (
            <div className="empty">
              No opposite amount in another account within 3 days. Often the other side's export
              doesn't cover this date yet; a later import links it automatically.
            </div>
          ) : (
            <table className="grid">
              <thead><tr><th>Date</th><th>Acct</th><th>Why</th><th /></tr></thead>
              <tbody>
                {current.suggestions.map((s, i) => (
                  <tr key={s.txn.id}>
                    <td className="mono">{s.txn.posted_date}</td>
                    <td className="mono">{acct(s.txn.account_id)}</td>
                    <td title={s.txn.raw_description}>{s.reason}</td>
                    <td className="num">
                      <button className={i === 0 && !s.unlinked ? "primary" : ""} disabled={busy}
                        onClick={() => void link(current.txn, s.txn)}>
                        Link {i === 0 && !s.unlinked && <span className="kbd">L</span>}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {current && (
            <div className="actions-row">
              <button disabled={busy} onClick={() => void notTransfer(current.txn)}>
                Not a transfer <span className="kbd">N</span>
              </button>
              <select ref={externalRef} value={external} onChange={(e) => setExternal(e.target.value ? Number(e.target.value) : "")}>
                <option value="">External or loan account…</option>
                {externals.map((a) => <option key={a.id} value={a.id}>{accountOption(a)} ↗</option>)}
              </select>
              <button disabled={busy || external === ""}
                onClick={() => external !== "" && void markExternal(current.txn, external)}>
                Mark external ↗ <span className="kbd">X</span>
              </button>
            </div>
          )}
        </section>
      </div>

      <TransferPatterns accounts={accounts} onChanged={load} />

      <section className="panel">
        <div className="panel-head">
          <span className="panel-title">Linked transfers</span>
          <div className="chips">
            {METHODS.map((m) => (
              <button key={m.value} className={`chip ${method === m.value ? "active" : ""}`}
                onClick={() => setMethod(m.value)}>
                {m.label} <span className="mono muted">
                  {m.value === "all" ? linked.length : linked.filter((t) => t.method === m.value).length}
                </span>
              </button>
            ))}
          </div>
        </div>
        <div className="scroll">
          <table className="grid">
            <thead>
              <tr><th>Date</th><th>From</th><th>To</th><th className="num">USD</th><th>Method</th><th /></tr>
            </thead>
            <tbody>
              {shown.map((t) => {
                const side = t.from_txn ?? t.to_txn;
                const ext = t.external_account_id ? `↗ ${accountLabel(byId.get(t.external_account_id))}` : "—";
                return (
                  <tr key={t.id}>
                    <td className="mono">{side?.posted_date}</td>
                    <td className="mono" title={t.from_txn?.raw_description}>{t.from_txn ? acct(t.from_txn.account_id) : ext}</td>
                    <td className="mono" title={t.to_txn?.raw_description}>{t.to_txn ? acct(t.to_txn.account_id) : ext}</td>
                    <td className="num mono xfer">{side ? formatTransfer(side.amount_cents) : ""}</td>
                    <td><span className="badge transfer">{t.method}{t.bank_ref ? ` · ${t.bank_ref}` : ""}</span></td>
                    <td className="num"><button disabled={busy} onClick={() => void unlink(t.id)}>Unlink</button></td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <div className="panel-foot mono">
          <span>{shown.length} transfers</span>
          <span className="muted">excluded from income and spending</span>
        </div>
      </section>

      {dismissed.length > 0 && (
        <section className="panel">
          <div className="panel-head">
            <span className="panel-title">Dismissed · not a transfer</span>
            <span className="mono muted">{dismissed.length} rows · never auto-matched</span>
          </div>
          <div className="scroll">
            <table className="grid">
              <thead><tr><th>Date</th><th>Acct</th><th>Description</th><th className="num">USD</th><th /></tr></thead>
              <tbody>
                {dismissed.map((d) => (
                  <tr key={d.id}>
                    <td className="mono">{d.posted_date}</td>
                    <td className="mono">{acct(d.account_id)}</td>
                    <td className="mono desc" title={d.raw_description}>{d.raw_description}</td>
                    <td className={`num mono ${signClass(d.amount_cents)}`}>{formatCents(d.amount_cents)}</td>
                    <td className="num"><button disabled={busy} onClick={() => void restore(d)}>Restore</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </>
  );
}
