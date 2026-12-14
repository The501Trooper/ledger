// Balance series helpers (plan M5). Points are end-of-day balances in cents, ascending.
import { monthBounds } from "./range";

export interface BalPoint {
  date: string;
  balance_cents: number;
}

/** End-of-day balance on `d`, carried forward; null before the first point. */
export function valueAt(points: BalPoint[], d: string): number | null {
  let v: number | null = null;
  for (const p of points) {
    if (p.date > d) break;
    v = p.balance_cents;
  }
  return v;
}

/** Dollars at the end of each month the series covers (the last month at its last point). */
export function monthEndValues(points: BalPoint[]): number[] {
  const first = points[0];
  const last = points.at(-1);
  if (!first || !last) return [];
  const out: number[] = [];
  let [y, m] = first.date.slice(0, 7).split("-").map(Number);
  for (;;) {
    const month = `${y}-${String(m).padStart(2, "0")}`;
    const end = monthBounds(month).end;
    out.push((valueAt(points, end < last.date ? end : last.date) ?? 0) / 100);
    if (month >= last.date.slice(0, 7)) return out;
    [y, m] = m === 12 ? [y + 1, 1] : [y, m + 1];
  }
}
