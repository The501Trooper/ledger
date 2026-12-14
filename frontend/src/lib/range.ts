// Date ranges for the analytics pages (global Range filter, DESIGN.md §5). ISO strings.

export type Preset = "mtd" | "last_month" | "3m" | "ytd" | "12m" | "all" | "custom";
export interface Range {
  start: string | null;
  end: string | null;
}

export const PRESETS: { value: Preset; label: string }[] = [
  { value: "mtd", label: "Month to date" },
  { value: "last_month", label: "Last month" },
  { value: "3m", label: "Last 3 months" },
  { value: "ytd", label: "Year to date" },
  { value: "12m", label: "Last 12 months" },
  { value: "all", label: "All time" },
  { value: "custom", label: "Custom" },
];

const pad = (n: number) => String(n).padStart(2, "0");
export const iso = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const parse = (s: string) => {
  const [y, m, d] = s.split("-").map(Number);
  return new Date(y, m - 1, d);
};
const firstOf = (y: number, m: number) => new Date(y, m, 1); // m may over/underflow
const lastOf = (y: number, m: number) => new Date(y, m + 1, 0);

export function presetRange(p: Preset, today = new Date()): Range {
  const y = today.getFullYear();
  const m = today.getMonth();
  const t = iso(today);
  switch (p) {
    case "mtd": return { start: iso(firstOf(y, m)), end: t };
    case "last_month": return { start: iso(firstOf(y, m - 1)), end: iso(lastOf(y, m - 1)) };
    case "3m": return { start: iso(firstOf(y, m - 2)), end: t };
    case "ytd": return { start: `${y}-01-01`, end: t };
    case "12m": return { start: iso(firstOf(y, m - 11)), end: t };
    default: return { start: null, end: null };
  }
}

/** The comparison period. A range starting on the 1st compares with the same number of
 * whole months before it (so MTD compares with all of last month); otherwise the same
 * number of days immediately before. */
export function previousRange(r: Range): Range | null {
  if (!r.start || !r.end) return null;
  const s = parse(r.start);
  const e = parse(r.end);
  if (s.getDate() === 1) {
    const months = (e.getFullYear() - s.getFullYear()) * 12 + e.getMonth() - s.getMonth() + 1;
    return {
      start: iso(firstOf(s.getFullYear(), s.getMonth() - months)),
      end: iso(lastOf(s.getFullYear(), s.getMonth() - 1)),
    };
  }
  const days = Math.round((e.getTime() - s.getTime()) / 86400000) + 1;
  const pe = new Date(s.getFullYear(), s.getMonth(), s.getDate() - 1);
  const ps = new Date(s.getFullYear(), s.getMonth(), s.getDate() - days);
  return { start: iso(ps), end: iso(pe) };
}

/** What a range is compared with (BUG-0005): the period just before, or the same period
 * a year earlier. */
export type Compare = "prev" | "year";

export const compareLabel = (c: Compare) => (c === "year" ? "a year earlier" : "previous period");

/** The same period a year earlier. A range starting on the 1st keeps whole months (so
 * MTD compares with all of that month last year); otherwise the same dates, with 29 Feb
 * becoming 28 Feb. */
function yearEarlier(r: Range): Range | null {
  if (!r.start || !r.end) return null;
  const s = parse(r.start);
  const e = parse(r.end);
  if (s.getDate() === 1) {
    return {
      start: iso(firstOf(s.getFullYear() - 1, s.getMonth())),
      end: iso(lastOf(e.getFullYear() - 1, e.getMonth())),
    };
  }
  const back = (d: Date) => {
    const last = lastOf(d.getFullYear() - 1, d.getMonth()).getDate();
    return new Date(d.getFullYear() - 1, d.getMonth(), Math.min(d.getDate(), last));
  };
  return { start: iso(back(s)), end: iso(back(e)) };
}

export function compareRange(r: Range, c: Compare): Range | null {
  return c === "year" ? yearEarlier(r) : previousRange(r);
}

export function monthsIn(r: { start: string; end: string }): string[] {
  const s = parse(r.start);
  const e = parse(r.end);
  const out: string[] = [];
  for (let d = firstOf(s.getFullYear(), s.getMonth()); d <= e; d = firstOf(d.getFullYear(), d.getMonth() + 1)) {
    out.push(`${d.getFullYear()}-${pad(d.getMonth() + 1)}`);
  }
  return out;
}

export function monthBounds(month: string): { start: string; end: string } {
  const [y, m] = month.split("-").map(Number);
  return { start: iso(firstOf(y, m - 1)), end: iso(lastOf(y, m - 1)) };
}

/** "Oct 2026" / "Oct 26" */
export function monthLabel(month: string, short = false): string {
  const [y, m] = month.split("-").map(Number);
  return new Date(y, m - 1, 1).toLocaleDateString("en-US", { month: "short", year: short ? "2-digit" : "numeric" });
}

export function rangeLabel(r: Range): string {
  if (!r.start && !r.end) return "all time";
  return `${r.start ?? "…"} → ${r.end ?? "…"}`;
}
