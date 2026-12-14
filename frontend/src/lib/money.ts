// Money formatting per docs/design/DESIGN.md §3. Amounts are always integer cents.

export const MINUS = "−";

const num = new Intl.NumberFormat("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

/** Table form: "−1,234.56" (U+2212), "+4,105.00", "0.00". No "$". Pass plus:false for balances. */
export function formatCents(cents: number, opts: { plus?: boolean } = {}): string {
  const body = num.format(Math.abs(cents) / 100);
  if (cents < 0) return MINUS + body;
  if (cents > 0 && opts.plus !== false) return "+" + body;
  return body;
}

/** Hero/tooltip form: "$1,234.56", "−$12.50". */
export function formatUsd(cents: number): string {
  const body = "$" + num.format(Math.abs(cents) / 100);
  return cents < 0 ? MINUS + body : body;
}

/** Own-account transfer: unsigned with the ⇄ glyph, e.g. "⇄ 500.00" (excluded from totals). */
export function formatTransfer(cents: number): string {
  return "⇄ " + num.format(Math.abs(cents) / 100);
}

/** "1,234.56" / "-$12.5" / "−1,234.56" / "+4.00" -> integer cents; null if invalid (max 2 decimals). */
export function parseDollarsToCents(text: string): number | null {
  const cleaned = text.trim().replace(/[$,\s]/g, "").replace(MINUS, "-");
  const m = /^([-+])?(\d+)(?:\.(\d{1,2}))?$/.exec(cleaned);
  if (!m) return null;
  const cents = Number(m[2]) * 100 + Number((m[3] ?? "").padEnd(2, "0"));
  return m[1] === "-" ? -cents : cents;
}

/** Savings rate as a percent; extreme negatives (tiny income) read as "< −100%". */
export function formatRate(r: number | null | undefined): string {
  if (r == null) return "—";
  if (r < -1) return "< " + MINUS + "100%";
  const p = Math.round(r * 100);
  return (p < 0 ? MINUS : "") + Math.abs(p) + "%";
}

/** Change in magnitude between two amounts as a percent (spending −50 → −80 is +60%). */
export function magnitudeChange(cur: number, prev: number): number | null {
  return prev ? ((Math.abs(cur) - Math.abs(prev)) / Math.abs(prev)) * 100 : null;
}

/** CSS class for a signed amount (see App.css: .pos / .neg / .zero). */
export function signClass(cents: number): string {
  return cents < 0 ? "neg" : cents > 0 ? "pos" : "zero";
}

/** `10-07` within the current year, `2025-10-07` otherwise (DESIGN.md §4). */
export function formatDate(isoDate: string, today = new Date()): string {
  return isoDate.startsWith(`${today.getFullYear()}-`) ? isoDate.slice(5) : isoDate;
}
