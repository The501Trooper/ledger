import { budgetBar } from "../lib/budgets";
import { formatCents } from "../lib/money";

/** Budget progress (DESIGN.md §5): 6px track, pace tick, rescale + hatch when over. */
export default function BudgetBar({ spent, budget, pace, caption = true }: {
  spent: number;
  budget: number;
  pace: number | null;
  caption?: boolean;
}) {
  const b = budgetBar(spent, budget, pace);
  return (
    <div className="budget">
      <div className={`budget-track ${b.state}`} role="progressbar" aria-valuenow={b.pct ?? undefined}
        aria-label={b.pct === null ? "zero budget" : `${b.pct}% of budget`}>
        <span className="budget-solid" style={{ width: `${b.solid}%` }} />
        {b.hatch > 0 && <span className="budget-hatch" style={{ width: `${b.hatch}%` }} />}
        {b.marker !== null && <span className="budget-marker" style={{ left: `${b.marker}%` }} />}
        {b.tick !== null && <span className="budget-tick" style={{ left: `${Math.min(100, b.tick)}%` }} title="today's pace" />}
      </div>
      {caption && (
        <div className="budget-caption mono">
          <span className={b.state === "over" ? "neg" : "muted"}>
            {b.pct === null ? (b.state === "over" ? "over" : "—") : b.pct < 0 ? "refund" : `${Math.round(b.pct)}%${b.state === "over" ? " · over" : ""}`}
          </span>
          <span className={b.leftCents < 0 ? "neg" : "muted"}>
            {b.leftCents < 0 ? `${formatCents(b.leftCents)} over` : `${formatCents(b.leftCents, { plus: false })} left`}
          </span>
        </div>
      )}
    </div>
  );
}
