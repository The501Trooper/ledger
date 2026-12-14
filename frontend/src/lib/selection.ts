// Small pure helpers for list selection and the combobox (kept here so they're testable).

/** Keep only selected ids that are still on screen, so a bulk action never hits rows the
 * owner can't see. Returns the same Set when nothing was dropped. */
export function reconcileSelection(selected: Set<number>, rows: { id: number }[]): Set<number> {
  const visible = new Set(rows.map((r) => r.id));
  const kept = [...selected].filter((id) => visible.has(id));
  return kept.length === selected.size ? selected : new Set(kept);
}

/** Combobox ↵: pick the highlighted option only if the owner typed something or moved the
 * highlight; on a freshly focused picker ↵ keeps the current value (and the page's ↵
 * action, e.g. "Label", runs instead). */
export function enterPicks(text: string, current: number, moved = false): boolean {
  return current >= 0 && (moved || text.trim() !== "");
}
