import { describe, expect, it } from "vitest";
import { LABEL_STATE, categoryLabel, flattenCategories, skippedNote } from "./labels";

describe("categoryLabel", () => {
  it("shows Group › Name, or just the name when they match", () => {
    expect(categoryLabel("Food", "Groceries")).toBe("Food › Groceries");
    expect(categoryLabel("Fees", "Fees")).toBe("Fees");
  });
});

describe("LABEL_STATE badges (DESIGN.md §5)", () => {
  it("uses the ○ ◐ ● glyphs", () => {
    expect(LABEL_STATE.unprocessed.glyph).toBe("○");
    expect(LABEL_STATE.auto.glyph).toBe("◐");
    expect(LABEL_STATE.reviewed.glyph).toBe("●");
  });
});

describe("flattenCategories", () => {
  it("flattens groups into options and hides archived ones unless kept", () => {
    const groups = [
      {
        id: 1, name: "Food", kind: "expense" as const, sort: 0,
        categories: [
          { id: 10, group_id: 1, name: "Groceries", sort: 0, archived: false, usage: 4 },
          { id: 11, group_id: 1, name: "Old", sort: 1, archived: true, usage: 2 },
        ],
      },
    ];
    expect(flattenCategories(groups).map((o) => o.id)).toEqual([10]);
    expect(flattenCategories(groups, 11).map((o) => o.id)).toEqual([10, 11]);
    expect(flattenCategories(groups)[0]).toMatchObject({ label: "Groceries", group: "Food", usage: 4 });
  });
});

describe("skippedNote (BUG-0018)", () => {
  it("says nothing when no split row was skipped, else counts them", () => {
    expect(skippedNote(0)).toBe("");
    expect(skippedNote(undefined)).toBe("");
    expect(skippedNote(1)).toBe(" · 1 split row keeps its parts' categories");
    expect(skippedNote(3)).toBe(" · 3 split rows keep their parts' categories");
  });
});
