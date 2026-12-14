// Recurring series helpers (plan M7): cadence labels, flags, and the Dashboard's
// "next 14 days" list.
import { formatCents, parseDollarsToCents } from "./money";
import { iso } from "./range";

export interface SeriesLike {
  id: number;
  name: string;
  state: "detected" | "confirmed" | "dismissed";
  next_expected_date: string;
  late_days?: number | null;
  missed: boolean;
  ended: boolean;
  price_change_from?: number | null;
  price_change_to?: number | null;
}

const CADENCE: Record<string, string> = {
  weekly: "weekly", biweekly: "every 2 weeks", semimonthly: "twice a month", monthly: "monthly",
  quarterly: "quarterly", yearly: "annual",
};
export const cadenceLabel = (c: string) => CADENCE[c] ?? c;

export interface Flag {
  tone: "warn" | "neg" | "muted";
  text: string;
}

/** `▲ price change` (by magnitude: ▲ = pays more), then `ended` (3 periods without a
 * charge), `! missed`, or `late n d`. */
export function flagsFor(s: SeriesLike): Flag[] {
  const out: Flag[] = [];
  if (s.price_change_from != null && s.price_change_to != null) {
    out.push({ tone: "warn", text: `${Math.abs(s.price_change_to) > Math.abs(s.price_change_from) ? "▲" : "▼"} price change` });
  }
  if (s.ended) out.push({ tone: "muted", text: "ended" });
  else if (s.missed) out.push({ tone: "neg", text: "! missed" });
  else if (s.late_days) out.push({ tone: "warn", text: `late ${s.late_days} d` });
  return out;
}

/** Not dismissed, missed or ended, due within `days` of today (late ones included); late first. */
export function upcoming<T extends SeriesLike>(series: T[], today = new Date(), days = 14): T[] {
  const until = iso(new Date(today.getFullYear(), today.getMonth(), today.getDate() + days));
  return series
    .filter((s) => s.state !== "dismissed" && !s.missed && !s.ended && s.next_expected_date <= until)
    .sort((a, b) => Number(!a.late_days) - Number(!b.late_days) || a.next_expected_date.localeCompare(b.next_expected_date));
}

/** Income first on the Recurring page, apart from charges (FEAT-0009). */
export function splitByKind<T extends { kind?: string }>(series: T[]): { income: T[]; charges: T[] } {
  return { income: series.filter((s) => s.kind === "income"), charges: series.filter((s) => s.kind !== "income") };
}

/** "−95.00", or a range: "−80.00 to −95.00 (typ −95.00)" (smaller magnitude first). */
export function amountText(s: { expected_cents: number; min_cents?: number; max_cents?: number }): string {
  const lo = s.min_cents ?? s.expected_cents;
  const hi = s.max_cents ?? s.expected_cents;
  // A spread of a few cents is rounding, not a range: show it only when it matters.
  const spread = Math.abs(hi - lo);
  if (spread <= 100 || spread <= 0.05 * Math.abs(s.expected_cents)) return formatCents(s.expected_cents);
  const [a, b] = [lo, hi].sort((x, y) => Math.abs(x) - Math.abs(y));
  return `${formatCents(a)} to ${formatCents(b)} (typ ${formatCents(s.expected_cents)})`;
}

/** What you type is a size; the income/charge switch decides the sign. Null when it
 * isn't an amount, or is zero. */
export function signedCents(text: string, kind: "income" | "charge"): number | null {
  const c = parseDollarsToCents(text);
  if (c === null || c === 0) return null;
  return kind === "income" ? Math.abs(c) : -Math.abs(c);
}

export interface AmountFields { ranged: boolean; amount: string; low: string; high: string }

/** The Edit dialog's amount part of a PATCH: {} when you didn't touch the amount (so a
 * detected amount keeps following real price changes), else the exact amount or the range.
 * Null when what you typed isn't an amount. */
export function amountPatch(
  init: AmountFields, cur: AmountFields, kind: "income" | "charge",
): Record<string, number | null> | null {
  const same = init.ranged === cur.ranged && init.amount === cur.amount
    && (!cur.ranged || (init.low === cur.low && init.high === cur.high));
  if (same) return {};
  const typ = cur.amount.trim() ? signedCents(cur.amount, kind) : null;
  if (!cur.ranged) return typ === null ? null : { amount_cents: typ, min_cents: null, max_cents: null };
  const lo = signedCents(cur.low, kind);
  const hi = signedCents(cur.high, kind);
  if (lo === null || hi === null || (cur.amount.trim() && typ === null)) return null;
  return { min_cents: lo, max_cents: hi, amount_cents: typ };
}
