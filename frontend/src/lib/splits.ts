// Split a charge into parts (FEAT-0007): what you type is a size, the charge decides the
// sign, and the parts must add up to the charge exactly.
import { formatCents, parseDollarsToCents } from "./money";

export interface PartRow { amount: string; category_id: number | null; note: string }
export interface Part { amount_cents: number; category_id: number | null; note: string }

const sized = (text: string, total: number): number | null => {
  const c = parseDollarsToCents(text);
  if (c === null || c === 0) return null;
  return total < 0 ? -Math.abs(c) : Math.abs(c);
};

/** What is still to allocate (in the charge's sign); blank or unreadable rows count as 0. */
export function remaining(total: number, rows: PartRow[]): number {
  return total - rows.reduce((n, r) => n + (sized(r.amount, total) ?? 0), 0);
}

/** The parts to save, or why they can't be saved yet. */
export function toParts(total: number, rows: PartRow[]): { parts: Part[] | null; error: string | null } {
  if (rows.length < 2) return { parts: null, error: "Add at least two parts" };
  const amounts = rows.map((r) => sized(r.amount, total));
  if (amounts.some((a) => a === null)) return { parts: null, error: "Every part needs an amount like 12.34" };
  const left = remaining(total, rows);
  if (left !== 0) {
    const over = Math.sign(left) !== Math.sign(total);
    return { parts: null, error: `${formatCents(Math.abs(left), { plus: false })} ${over ? "over the charge" : "left to allocate"}` };
  }
  return {
    parts: rows.map((r, i) => ({ amount_cents: amounts[i]!, category_id: r.category_id, note: r.note.trim() })),
    error: null,
  };
}

/** The parts back as editable rows. */
export const toRows = (parts: Part[]): PartRow[] =>
  parts.map((p) => ({ amount: formatCents(Math.abs(p.amount_cents), { plus: false }), category_id: p.category_id ?? null, note: p.note ?? "" }));

/** The Grid's category cell for a split charge: a short text, and every part on hover. */
export function splitSummary(parts: Part[], categoryName: (id: number) => string) {
  return {
    text: `Split · ${parts.length} categories`,
    title: parts
      .map((p) => `${formatCents(p.amount_cents)} ${p.category_id ? categoryName(p.category_id) : "Uncategorized"}${p.note ? ` · ${p.note}` : ""}`)
      .join("\n"),
  };
}
