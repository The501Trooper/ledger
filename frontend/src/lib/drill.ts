// Drill-down from an analytics figure to Review › Grid (DESIGN.md §6): the Grid shows
// exactly the counted rows (posted, not transfers) behind the clicked number.

export interface Drill {
  start: string | null;
  end: string | null;
  account_id?: number | null;
  category_id?: number | null;
  category_group_id?: number | null;
  uncategorized?: boolean;
  payee_id?: number | null;
  normalized_key?: string | null;
  tag_id?: number | null;
  /** Merchant leaves hold only rows without a payee. */
  no_payee?: boolean;
  /** Spending figures must not pull in income rows of the same filter (and vice versa). */
  kind?: "income" | "spending";
  /** An account group (FEAT-0016): the rows counted in it, moved money included. */
  group_id?: number | null;
  /** Under a group: money moved to or from this account. */
  moved_to_account_id?: number | null;
  /** Under a group: only the money moved in or out of it. */
  moved?: boolean;
  from?: string;
}

export function gridUrl(d: Drill): string {
  // A group decides which transfers count (those crossing it); otherwise none do.
  const p = new URLSearchParams(d.group_id != null ? { status: "posted" } : { transfer: "0", status: "posted" });
  const add = (k: string, v: string | number | null | undefined) => {
    if (v !== null && v !== undefined && v !== "") p.set(k, String(v));
  };
  add("start", d.start);
  add("end", d.end);
  add("account_id", d.account_id);
  add("group_id", d.group_id);
  add("moved_to_account_id", d.moved_to_account_id);
  if (d.moved) p.set("moved", "1");
  add("category_id", d.category_id);
  add("category_group_id", d.category_group_id);
  if (d.uncategorized) p.set("uncategorized", "1");
  add("payee_id", d.payee_id);
  add("normalized_key", d.normalized_key);
  add("tag_id", d.tag_id);
  if (d.no_payee) p.set("no_payee", "1");
  add("kind", d.kind);
  add("from", d.from);
  return `/review/grid?${p.toString()}`;
}
