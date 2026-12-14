// Global keyboard map (DESIGN.md §7, FEAT-0013): G-key navigation and command palette
// matching. The components live in components/CommandPalette.tsx and ShortcutSheet.tsx.
import { rankOptions } from "./fuzzy";

/** G then this key goes to the page. */
export const GO: Record<string, { path: string; label: string }> = {
  d: { path: "/dashboard", label: "Dashboard" },
  r: { path: "/review/groups", label: "Review" },
  i: { path: "/imports", label: "Imports" },
  u: { path: "/rules", label: "Rules" },
  s: { path: "/spending", label: "Spending" },
  c: { path: "/cash-flow", label: "Cash flow" },
  b: { path: "/balances", label: "Balances" },
  g: { path: "/budgets", label: "Budgets" },
  e: { path: "/recurring", label: "Recurring" },
  ",": { path: "/accounts", label: "Settings" },
};
export const CHORD_MS = 1500;

/** The page for a "G x" chord, or null. `prev` is the previous key press. */
export function chordTarget(prev: { key: string; at: number } | null, key: string, now: number): string | null {
  if (!prev || prev.key.toLowerCase() !== "g" || now - prev.at > CHORD_MS) return null;
  return GO[key.toLowerCase()]?.path ?? null;
}

const NOT_TYPING = new Set(["checkbox", "radio", "button", "submit", "reset", "range", "color", "file"]);

/** True while typing in a field, where single-letter shortcuts must not fire. A focused
 * checkbox or button is not typing (BUG-0012). Duck-typed so it is testable without a DOM. */
export function isTypingTarget(t: EventTarget | null): boolean {
  const el = t as { tagName?: string; type?: string; isContentEditable?: boolean } | null;
  if (!el?.tagName) return false;
  if (el.isContentEditable) return true;
  if (el.tagName === "INPUT") return !NOT_TYPING.has((el.type ?? "").toLowerCase());
  return el.tagName === "SELECT" || el.tagName === "TEXTAREA";
}

export interface PaletteItem {
  id: string;
  label: string;
  hint?: string;
}

/** Everything for an empty query; otherwise word-prefix matches, best first. */
export function paletteMatches(query: string, items: PaletteItem[]): PaletteItem[] {
  if (!query.trim()) return items;
  // usage = position, so equal matches keep the list order (pages before commands)
  const opts = items.map((it, i) => ({ id: i, label: it.label, usage: items.length - i }));
  return rankOptions(query, opts, items.length).map((r) => items[r.option.id]);
}
