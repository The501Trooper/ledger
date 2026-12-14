import { useEffect, useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import { api } from "../../api/client";
import Page from "../../components/Page";
import { useProgress } from "../../lib/review";

/** Review workspace: progress header and tabs (DESIGN.md §8 Review). */
export default function ReviewPage() {
  const p = useProgress();
  const [pending, setPending] = useState<number | null>(null);
  useEffect(() => {
    const load = () => void api.GET("/api/review/pending").then(({ data }) => data && setPending(data.length));
    load();
    window.addEventListener("ledger:pending-changed", load);
    return () => window.removeEventListener("ledger:pending-changed", load);
  }, []);
  const pct = (n: number) => (p && p.total ? `${(100 * n) / p.total}%` : "0%");
  return (
    <Page
      title="Review"
      context={
        p && (
          <span className="progress-line">
            <span className="progress-bar" aria-hidden>
              <span className="seg reviewed" style={{ width: pct(p.reviewed) }} />
              <span className="seg auto" style={{ width: pct(p.auto) }} />
              <span className="seg xfer-seg" style={{ width: pct(p.transfers) }} />
            </span>
            {p.processed.toLocaleString()} / {p.total.toLocaleString()} processed ·{" "}
            <span title="reviewed">● {p.reviewed.toLocaleString()}</span>{" "}
            <span title="labeled by a rule">◐ {p.auto.toLocaleString()}</span>{" "}
            <span title="transfers">⇄ {p.transfers.toLocaleString()}</span>{" "}
            <span className="warn-text" title="unprocessed">○ {p.unprocessed.toLocaleString()}</span>
          </span>
        )
      }
    >
      <nav className="tabs">
        <NavLink to="/review/groups">Groups {p && <span className="mono muted">{p.in_groups}</span>}</NavLink>
        <NavLink to="/review/grid">Grid {p && <span className="mono muted">{p.total}</span>}</NavLink>
        <NavLink to="/review/transfers">Transfers</NavLink>
        <NavLink to="/review/pending">Pending {pending ? <span className="mono warn-text">{pending}</span> : null}</NavLink>
      </nav>
      <Outlet />
    </Page>
  );
}
