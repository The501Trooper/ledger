// Label display helpers (DESIGN.md §5 badges and combobox).
import type { components } from "../api/schema";
import type { Option } from "./fuzzy";

type CategoryGroup = components["schemas"]["CategoryGroupOut"];
export type LabelState = components["schemas"]["TransactionOut"]["label_state"];

/** "Food › Groceries"; a standalone category (group named the same) shows once. */
export function categoryLabel(group: string | undefined, name: string): string {
  return group && group !== name ? `${group} › ${name}` : name;
}

export const LABEL_STATE: Record<LabelState, { glyph: string; text: string; badge: string }> = {
  unprocessed: { glyph: "○", text: "Unprocessed", badge: "warning" },
  auto: { glyph: "◐", text: "Rule", badge: "accent" },
  reviewed: { glyph: "●", text: "Reviewed", badge: "positive" },
};

/** Category options for a picker. Archived categories are hidden unless `keepId` is one. */
export function flattenCategories(groups: CategoryGroup[], keepId?: number | null): Option[] {
  return groups.flatMap((g) =>
    (g.categories ?? [])
      .filter((c) => !c.archived || c.id === keepId)
      .map((c) => ({ id: c.id, label: c.name, group: g.name, usage: c.usage ?? 0 })),
  );
}

/** Toast suffix after a bulk label: split rows keep their parts' categories (BUG-0018). */
export function skippedNote(n: number | undefined): string {
  if (!n) return "";
  return ` · ${n} split ${n === 1 ? "row keeps its" : "rows keep their"} parts' categories`;
}
