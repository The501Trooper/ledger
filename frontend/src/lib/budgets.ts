// Budget progress (DESIGN.md §5) and month helpers for the Budgets page (plan M6).

export type BudgetState = "under" | "warn" | "over";

export interface Bar {
  /** Percent of the budget spent; null for a zero budget. */
  pct: number | null;
  state: BudgetState;
  /** Widths in % of the track. */
  solid: number;
  hatch: number;
  /** Where the budget line sits when over (the track rescales to the amount spent). */
  marker: number | null;
  /** Today's pace tick, in % of the track; null outside the current month. */
  tick: number | null;
  /** Budget − spent: negative when over. */
  leftCents: number;
}

const WARN_AT = 0.85; // same threshold as the API's row state

export function budgetBar(spentCents: number, budgetCents: number, pace: number | null): Bar {
  const leftCents = budgetCents - spentCents;
  const pct = budgetCents > 0 ? Math.round((spentCents / budgetCents) * 1000) / 10 : null;
  if (spentCents > budgetCents) {
    const solid = (budgetCents / spentCents) * 100;
    return {
      pct, state: "over", solid, hatch: 100 - solid, marker: solid,
      tick: pace === null ? null : pace * solid, leftCents,
    };
  }
  const share = budgetCents > 0 ? spentCents / budgetCents : 0;
  return {
    pct,
    state: budgetCents > 0 && share >= WARN_AT ? "warn" : "under",
    solid: Math.max(0, share) * 100,
    hatch: 0,
    marker: null,
    tick: pace === null ? null : pace * 100,
    leftCents,
  };
}

export function monthShift(month: string, n: number): string {
  const [y, m] = month.split("-").map(Number);
  const i = y * 12 + (m - 1) + n;
  return `${Math.floor(i / 12)}-${String((i % 12) + 1).padStart(2, "0")}`;
}

/** Day of month / days in month, for the current month only. */
export function paceFor(month: string, today = new Date()): number | null {
  const cur = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}`;
  if (month !== cur) return null;
  return today.getDate() / new Date(today.getFullYear(), today.getMonth() + 1, 0).getDate();
}
