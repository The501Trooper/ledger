import type { FilePreview } from "../api/client";

export function committable(p: FilePreview): boolean {
  return p.error === null && !p.already_imported && p.account_id !== null;
}

export function previewStatus(p: FilePreview): string {
  if (p.error) return p.error;
  if (p.already_imported) return "Already imported";
  if (p.account_id === null) return "Choose or create an account";
  if (p.rows_new === 0 && p.rows_pending_updated === 0) return "Nothing new";
  return "Ready";
}

/** Two or more ready files for one account: each preview counted only against stored
 * data, so their overlap is counted twice and batch totals are an upper bound. */
export function batchOverlap(previews: FilePreview[]): boolean {
  const seen = new Set<number>();
  for (const p of previews.filter(committable)) {
    if (p.account_id == null) continue;
    if (seen.has(p.account_id)) return true;
    seen.add(p.account_id);
  }
  return false;
}
