import { useCallback, useEffect, useState } from "react";
import { api, errorText } from "../api/client";
import type { components } from "../api/schema";
import ErrorBox from "../components/ErrorBox";
import Page from "../components/Page";
import { formatBytes } from "../lib/bytes";

type Backups = components["schemas"]["BackupListOut"];

const when = (iso: string) => iso.slice(0, 16).replace("T", " ");
const KIND: Record<string, string> = { nightly: "Nightly", manual: "Manual", safety: "Safety copy" };

/**
 * Data & backups (spec §8, plan M8 ruling 9): Backup now, the backup list with downloads,
 * and the export zip. Restoring is a documented manual step (README "Backup and restore"),
 * never a button.
 */
export default function DataPage() {
  const [data, setData] = useState<Backups | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [exporting, setExporting] = useState(false);

  // Fetch first, so a failure shows here instead of downloading the error as a file.
  async function exportZip() {
    setExporting(true);
    try {
      const res = await fetch("/api/export");
      if (!res.ok) throw new Error(`${res.status} ${await res.text()}`);
      const url = URL.createObjectURL(await res.blob());
      const a = document.createElement("a");
      a.href = url;
      a.download = /filename="([^"]+)"/.exec(res.headers.get("content-disposition") ?? "")?.[1] ?? "ledger-export.zip";
      a.click();
      URL.revokeObjectURL(url);
      setError(null);
    } catch (e) {
      setError(`Export failed: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setExporting(false);
    }
  }

  const load = useCallback(async () => {
    const { data: d, error: err } = await api.GET("/api/backups");
    if (d) setData(d);
    if (err) setError(errorText(err));
  }, []);
  useEffect(() => {
    void load();
  }, [load]);

  async function backupNow() {
    setBusy(true);
    const { error: err } = await api.POST("/api/backups");
    setBusy(false);
    setError(err ? errorText(err) : null);
    await load();
  }

  const nightly = data?.nightly_hour == null
    ? "Nightly backups are off"
    : `Nightly at ${String(data.nightly_hour).padStart(2, "0")}:00 · last ${data.last_nightly ? when(data.last_nightly) : "not yet"}`;

  return (
    <Page title="Data & backups" context={nightly}
      actions={
        <>
          <button disabled={exporting} onClick={() => void exportZip()}>{exporting ? "Exporting…" : "Export zip"}</button>
          <button className="primary" disabled={busy} onClick={() => void backupNow()}>{busy ? "Backing up…" : "Backup now"}</button>
        </>
      }>
      {error && <ErrorBox message={error} />}
      {data?.last_error && (
        <ErrorBox message={`The last backup failed${data.last_error_at ? ` at ${when(data.last_error_at)}` : ""}: ${data.last_error}. It retries hourly; Backup now tries immediately.`} />
      )}
      {data?.mirror_error && (
        <div className="callout"><span className="warn-text">NAS copy failed: {data.mirror_error}. Local backups are fine; missing copies are sent on the next backup.</span></div>
      )}
      <section className="panel">
        <div className="panel-head">
          <span className="panel-title">Backups · {data?.backups.length ?? 0}</span>
          <span className="mono muted">
            every file is verified · keeps {data?.keep ?? "?"} nightly + {data?.keep ?? "?"} manual · safety copies 90 days
            {data?.mirror ? ` · copied to ${data.mirror}` : " · no NAS copy (see README)"}
          </span>
        </div>
        <table className="grid">
          <thead><tr><th>Date</th><th>Kind</th><th>Reason</th><th className="num">Size</th><th /></tr></thead>
          <tbody>
            {(data?.backups ?? []).map((b) => (
              <tr key={b.name}>
                <td className="mono">{when(b.created)}</td>
                <td>{KIND[b.kind] ?? b.kind}</td>
                <td className="mono muted">{b.reason}</td>
                <td className="num mono">{formatBytes(b.size)}</td>
                <td><a href={`/api/backups/${encodeURIComponent(b.name)}`} download>download</a></td>
              </tr>
            ))}
          </tbody>
        </table>
        {data && data.backups.length === 0 && <div className="empty">No backups yet. Backup now makes the first one.</div>}
        <div className="panel-foot mono muted">
          <span>To restore: stop the container, move ledger.db and its -wal/-shm aside, copy a backup in as ledger.db, start. Full steps in the README.</span>
        </div>
      </section>
    </Page>
  );
}
