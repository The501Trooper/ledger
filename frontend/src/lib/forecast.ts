// Cash-flow forecast line (FEAT-0009): the server sends the starting balance and dated
// items; the line is drawn here so items can be switched on and off without a round trip.

export interface ForecastInput {
  start_date: string;
  start_balance_cents: number;
  days: number;
  daily_spend_cents: number;
  entries: { key: string; date: string; amount_cents: number; min_cents: number; max_cents: number }[];
}

export interface ForecastPoint {
  date: string;
  balance_cents: number; // typical amounts
  low_cents: number; // every item at its least favourable amount
  high_cents: number; // every item at its most favourable amount
}

const pad = (n: number) => String(n).padStart(2, "0");
const isoDay = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;

/** Day 0 is today's balance; each later day adds that day's enabled items, and the
 * typical line also the everyday band (when on). The best and worst lines carry only the
 * dated items (spec; BUG-0017). `lowest` is on the typical line, `worst` on the low line. */
export function project(f: ForecastInput, off: Set<string>, band: boolean) {
  const byDay = new Map<string, { amount: number; low: number; high: number }>();
  for (const e of f.entries) {
    if (off.has(e.key)) continue;
    const d = byDay.get(e.date) ?? { amount: 0, low: 0, high: 0 };
    d.amount += e.amount_cents;
    d.low += Math.min(e.min_cents, e.max_cents);
    d.high += Math.max(e.min_cents, e.max_cents);
    byDay.set(e.date, d);
  }
  const [y, m, d0] = f.start_date.split("-").map(Number);
  const daily = band ? f.daily_spend_cents : 0;
  let bal = f.start_balance_cents;
  let low = bal;
  let high = bal;
  const points: ForecastPoint[] = [];
  for (let i = 0; i <= f.days; i++) {
    const date = isoDay(new Date(y, m - 1, d0 + i));
    if (i > 0) {
      const day = byDay.get(date);
      bal += daily + (day?.amount ?? 0);
      low += day?.low ?? 0;
      high += day?.high ?? 0;
    }
    points.push({ date, balance_cents: bal, low_cents: low, high_cents: high });
  }
  const minBy = (k: "balance_cents" | "low_cents") =>
    points.reduce((best, p) => (p[k] < best[k] ? p : best), points[0]);
  const lo = minBy("balance_cents");
  const worst = minBy("low_cents");
  return {
    points,
    lowest: { date: lo.date, balance_cents: lo.balance_cents },
    worst: { date: worst.date, balance_cents: worst.low_cents },
  };
}
