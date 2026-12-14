import { describe, expect, it } from "vitest";
import { parseCategoryText } from "./labelStore";

const groups = [
  { id: 1, name: "Food", kind: "expense" as const, sort: 0, categories: [] },
  { id: 2, name: "Fees", kind: "expense" as const, sort: 1, categories: [] },
];

describe("parseCategoryText", () => {
  it("targets an existing group with / or ›, case-insensitively", () => {
    expect(parseCategoryText("food/Coffee", groups)).toEqual({ groupId: 1, groupName: "Food", name: "Coffee" });
    expect(parseCategoryText("Food › Bakery", groups)).toEqual({ groupId: 1, groupName: "Food", name: "Bakery" });
  });

  it("makes a standalone category when no group matches", () => {
    expect(parseCategoryText("Pets", groups)).toEqual({ groupId: null, groupName: "Pets", name: "Pets" });
    expect(parseCategoryText("Pets/Vet", groups)).toEqual({ groupId: null, groupName: "Pets/Vet", name: "Pets/Vet" });
  });
});
