import { isTypingTarget } from "./keys";
// Review workspace plumbing: change events and the progress hook.
import { useEffect, useState } from "react";
import { api, type Progress } from "../api/client";

const LABELS_CHANGED = "ledger:labels-changed";

/** Tell the header and nav that labels changed (progress counts may have moved). */
export function notifyLabelsChanged() {
  window.dispatchEvent(new Event(LABELS_CHANGED));
}

export function useProgress(): Progress | null {
  const [p, setP] = useState<Progress | null>(null);
  useEffect(() => {
    const load = () => void api.GET("/api/review/progress").then(({ data }) => data && setP(data));
    load();
    window.addEventListener(LABELS_CHANGED, load);
    window.addEventListener("ledger:transfers-changed", load);
    return () => {
      window.removeEventListener(LABELS_CHANGED, load);
      window.removeEventListener("ledger:transfers-changed", load);
    };
  }, []);
  return p;
}

/** True when a key event comes from a text field (page shortcuts should stand aside).
 * A focused checkbox or button is not a text field. */
export function fromField(e: KeyboardEvent): boolean {
  return isTypingTarget(e.target);
}

/** "Mar 2025 – Oct 2026" style span for a group, or a single month. */
export function monthSpan(first: string, last: string): string {
  const fmt = (d: string) =>
    new Date(`${d}T00:00:00`).toLocaleDateString("en-US", { month: "short", year: "2-digit" });
  const a = fmt(first);
  const b = fmt(last);
  return a === b ? a : `${a} – ${b}`;
}
