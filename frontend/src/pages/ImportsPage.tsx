import { useCallback, useEffect, useState } from "react";
import {
  api, errorText, type Account, type AccountKind, type CommitResult, type Coverage,
  type FilePreview, type ImportRecord,
} from "../api/client";
import ErrorBox from "../components/ErrorBox";
import { accountOption } from "../lib/accounts";
import Page from "../components/Page";
import { batchOverlap, committable, previewStatus } from "../lib/imports";
import { notifyTransfersChanged } from "./TransfersPage";

/** An import changes recurring series, budget actuals and pending rows: refresh the nav
 * counts and any open page that listens (BUG-0008). */
function notifyImportChanged() {
  for (const ev of ["ledger:recurring-changed", "ledger:budgets-changed", "ledger:pending-changed", "ledger:labels-changed"]) {
    window.dispatchEvent(new Event(ev));
  }
}

function statusBadge(p: FilePreview) {
  const text = previewStatus(p);
  const kind = p.error ? "negative" : committable(p) ? (text === "Ready" ? "positive" : "neutral") : "warning";
  return <span className={`badge ${kind}`}>{p.already_imported ? "= " : ""}{text}</span>;
}

export default function ImportsPage() {
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [previews, setPreviews] = useState<FilePreview[]>([]);
  const [results, setResults] = useState<CommitResult[]>([]);
  const [history, setHistory] = useState<ImportRecord[]>([]);
  const [coverage, setCoverage] = useState<Coverage[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [over, setOver] = useState(false);
  const [busy, setBusy] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState<number | null>(null);

  const load = useCallback(async () => {
    const [a, h, c] = await Promise.all([
      api.GET("/api/accounts"), api.GET("/api/imports"), api.GET("/api/accounts/coverage"),
    ]);
    if (a.data) setAccounts(a.data);
    if (h.data) setHistory(h.data);
    if (c.data) setCoverage(c.data);
  }, []);
  useEffect(() => {
    void load();
  }, [load]);

  async function upload(files: FileList | null) {
    if (!files || files.length === 0) return;
    const form = new FormData();
    Array.from(files).forEach((f) => form.append("files", f));
    setBusy(true);
    try {
      const res = await fetch("/api/imports/preview", { method: "POST", body: form });
      if (!res.ok) return setError(errorText(await res.json()));
      setError(null);
      setResults([]);
      setPreviews(await res.json());
    } catch (e) {
      setError(`Upload failed: ${String(e)}`);
    } finally {
      setBusy(false);
    }
  }

  async function repreview(token: string, accountId: number | null) {
    const { data, error } = await api.POST("/api/imports/repreview", {
      body: { token, account_id: accountId },
    });
    if (error) return setError(errorText(error));
    setPreviews((ps) => ps.map((p) => (p.token === token ? data : p)));
  }

  async function createAccountFor(p: FilePreview) {
    if (!p.last4) return;
    const { data, error } = await api.POST("/api/accounts", {
      body: { last4: p.last4, name: `Chase ${p.last4}`, kind: (p.suggested_kind ?? "checking") as AccountKind },
    });
    if (error) return setError(errorText(error));
    await load();
    // Every staged file for the same last4 now resolves to the new account.
    for (const q of previews.filter((x) => x.last4 === p.last4)) await repreview(q.token, data.id);
  }

  async function commitAll() {
    const items = previews.filter(committable).map((p) => ({ token: p.token, account_id: p.account_id }));
    setBusy(true);
    const { data, error } = await api.POST("/api/imports/commit", { body: { items } });
    setBusy(false);
    if (error) return setError(errorText(error));
    setResults(data);
    setPreviews([]);
    await load();
    notifyTransfersChanged();
    notifyImportChanged();
  }

  async function remove(id: number) {
    if (confirmDelete !== id) return setConfirmDelete(id);
    setConfirmDelete(null);
    const { error } = await api.DELETE("/api/imports/{import_id}", { params: { path: { import_id: id } } });
    setError(error ? errorText(error) : null);
    await load();
    if (error) return; // nothing changed
    notifyTransfersChanged();
    notifyImportChanged();
  }

  const acctLabel = (id: number) => {
    const a = accounts.find((x) => x.id === id);
    return a ? accountOption(a) : String(id);
  };
  const ready = previews.filter(committable);
  const sum = (k: "rows_new" | "rows_pending_updated") => ready.reduce((n, p) => n + p[k], 0);

  return (
    <Page
      title="Imports"
      context={`${history.length} imports · ${coverage.length} tracked accounts`}
      actions={previews.length > 0 && (
        <button className="primary" disabled={busy || ready.length === 0} onClick={() => void commitAll()}>
          Commit {ready.length} file(s) · {batchOverlap(previews) ? "up to " : ""}{sum("rows_new")} new, {sum("rows_pending_updated")} updated{batchOverlap(previews) ? " · counts may shift" : ""}
        </button>
      )}
    >
      {error && <ErrorBox message={error} />}
      <label
        className={`dropzone ${over ? "over" : ""}`}
        onDragOver={(e) => { e.preventDefault(); setOver(true); }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); void upload(e.dataTransfer.files); }}
      >
        {busy ? "Working…" : over
          ? "Release to parse · nothing is written until you commit"
          : "Drop Chase CSV exports or a saved loan history page (.htm) here · or choose files · multiple OK"}
        <input type="file" accept=".csv,text/csv,.htm,.html,text/html" multiple hidden
          onChange={(e) => { void upload(e.target.files); e.target.value = ""; }} />
      </label>

      {previews.length > 0 && (
        <section className="panel">
          <div className="panel-head">
            <span className="panel-title">Preview</span>
            <span className="mono muted">nothing is written until you commit</span>
          </div>
          <table className="grid">
            <thead>
              <tr><th>File</th><th>Account</th><th>Range</th><th className="num">Rows</th><th className="num">New</th>
                <th className="num">= Duplicate</th><th className="num">Pending → updated</th><th>Status</th></tr>
            </thead>
            <tbody>
              {previews.map((p) => (
                <tr key={p.token}>
                  <td className="mono">{p.filename}</td>
                  <td>
                    <select value={p.account_id ?? ""} onChange={(e) => void repreview(p.token, e.target.value ? Number(e.target.value) : null)}>
                      <option value="">—</option>
                      {accounts.filter((a) => a.kind !== "external").map((a) => (
                        <option key={a.id} value={a.id}>{accountOption(a)}</option>
                      ))}
                    </select>{" "}
                    {p.account_id === null && p.last4 && !p.error && (
                      <button onClick={() => void createAccountFor(p)}>Create ··{p.last4}</button>
                    )}
                  </td>
                  <td className="mono">{p.min_date ? `${p.min_date} → ${p.max_date}` : "—"}</td>
                  <td className="num mono">{p.rows_total}</td>
                  <td className="num mono pos">{p.rows_new}</td>
                  <td className="num mono muted">{p.rows_duplicate}</td>
                  <td className="num mono">{p.rows_pending_updated}</td>
                  <td>
                    {statusBadge(p)}
                    {p.notices?.map((n) => <div key={n} className="warn-text" style={{ fontSize: 12 }}>! {n}</div>)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      {results.length > 0 && (
        <section className="panel">
          <div className="panel-head"><span className="panel-title">Result</span></div>
          <table className="grid">
            <tbody>
              {results.map((r) => (
                <tr key={r.token}>
                  {r.ok && r.import ? (
                    <td>
                      <span className="mono">{r.import.original_filename}</span>: {r.import.rows_new} new,{" "}
                      {r.import.rows_duplicate} duplicate, {r.import.rows_pending_updated} pending updated,{" "}
                      <span className="xfer">⇄ {r.import.transfers_matched} transfers matched</span>
                      {r.import.warnings.map((w) => <div key={w} className="warn-text">! {w}</div>)}
                    </td>
                  ) : (
                    <td><span className="badge negative">! {r.error}</span></td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      <section className="panel">
        <div className="panel-head">
          <span className="panel-title">Coverage</span>
          <span className="mono muted">gaps = date spans with no export</span>
        </div>
        <table className="grid">
          <thead><tr><th>Account</th><th>Covered ranges</th><th>Gaps</th><th title="A week before the last covered day, so late postings are caught">Next export from</th></tr></thead>
          <tbody>
            {coverage.map((c) => (
              <tr key={c.account_id}>
                <td>{acctLabel(c.account_id)}</td>
                <td className="mono">{c.ranges.map((r) => `${r.start} → ${r.end}`).join(", ") || <span className="muted">no data</span>}</td>
                <td className={`mono ${c.gaps.length ? "warn-text" : "muted"}`}>
                  {c.gaps.map((g) => `${g.start} → ${g.end}`).join(", ") || "none"}
                </td>
                <td className="mono">{c.next_export_from ?? <span className="muted">—</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="panel">
        <div className="panel-head">
          <span className="panel-title">Upload history</span>
          <span className="mono muted">{history.length} imports</span>
        </div>
        {history.length === 0 ? (
          <div className="empty">No imports yet. Drop your Chase exports above.</div>
        ) : (
          <table className="grid">
            <thead>
              <tr><th>Imported</th><th>File</th><th>Account</th><th>Range</th><th className="num">New</th>
                <th className="num">Dup</th><th className="num">Updated</th><th className="num">⇄</th><th>Warnings</th><th /></tr>
            </thead>
            <tbody>
              {history.map((h) => (
                <tr key={h.id}>
                  <td className="mono">{new Date(h.imported_at + "Z").toLocaleString()}</td>
                  <td className="mono"><a href={`/api/imports/${h.id}/file`}>{h.original_filename}</a></td>
                  <td>{h.account_name} {h.account_last4 && <span className="mono muted">··{h.account_last4}</span>}</td>
                  <td className="mono">{h.min_date ? `${h.min_date} → ${h.max_date}` : "—"}</td>
                  <td className="num mono">{h.rows_new}</td>
                  <td className="num mono muted">{h.rows_duplicate}</td>
                  <td className="num mono">{h.rows_pending_updated}</td>
                  <td className="num mono xfer">{h.transfers_matched}</td>
                  <td title={h.warnings.join("\n")}>
                    {h.warnings.length > 0 && <span className="badge warning">! {h.warnings.length}</span>}
                  </td>
                  <td className="num">
                    <button className="danger" onClick={() => void remove(h.id)}>
                      {confirmDelete === h.id ? `Delete ${h.rows_new} rows?` : "Delete"}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </Page>
  );
}
