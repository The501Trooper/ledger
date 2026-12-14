import { useEffect, useState } from "react";

type MonthFigures = { month: string; count: number; income_cents: number; spending_cents: number };

/** Average of the last 12 complete months, counting only months since the first data:
 * a history that starts in July isn't averaged over empty months before it (BUG-0005). */
export function pastAverage(
  months: MonthFigures[], thisMonth: string, k: "income_cents" | "spending_cents",
): number {
  const past = months.filter((m) => m.month < thisMonth);
  const first = past.findIndex((m) => m.count > 0);
  const window = first < 0 ? [] : past.slice(first).slice(-12);
  return window.length ? window.reduce((n, m) => n + m[k], 0) / window.length : 0;
}

export function msUntilMidnight(now: Date): number {
  const next = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
  return next.getTime() - now.getTime();
}

/** Today's date, which rolls over at local midnight so a page left open stays current. */
export function useToday(): Date {
  const [today, setToday] = useState(() => new Date());
  useEffect(() => {
    const t = window.setTimeout(() => setToday(new Date()), msUntilMidnight(today) + 1000);
    return () => window.clearTimeout(t);
  }, [today]);
  return today;
}

export const STALE_AFTER_DAYS = 10;

type CoverageLike = { account_id: number; ranges: { start: string; end: string }[] };
type AccountLike = { id: number; kind: string; name: string };

/** Tracked accounts whose newest imported day is more than `days` old, oldest first: a
 * reminder to export again before the figures drift. Accounts with no data yet are left
 * to Imports. */
export function staleAccounts<A extends AccountLike>(
  coverage: CoverageLike[], accounts: A[], today: Date, days = STALE_AFTER_DAYS,
): { account: A; last: string; days: number }[] {
  const byId = new Map(accounts.map((a) => [a.id, a]));
  const midnight = new Date(today.getFullYear(), today.getMonth(), today.getDate()).getTime();
  return coverage.flatMap((c) => {
    const account = byId.get(c.account_id);
    const last = c.ranges.reduce<string | null>((m, r) => (!m || r.end > m ? r.end : m), null);
    if (!account || account.kind === "external" || !last) return [];
    const [y, m, d] = last.split("-").map(Number);
    const age = Math.round((midnight - new Date(y, m - 1, d).getTime()) / 86_400_000);
    return age > days ? [{ account, last, days: age }] : [];
  }).sort((a, b) => b.days - a.days);
}
