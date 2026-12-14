import { describe, expect, it } from "vitest";
import { undoAfterRestore } from "./pending";

describe("undoAfterRestore", () => {
  const undo = { ids: [1, 2], text: "Dismissed 2 pending rows" };
  it("keeps an unrelated dismissal undoable", () => {
    expect(undoAfterRestore(undo, [7])).toBe(undo);
  });
  it("drops the restored rows and clears once nothing is left", () => {
    expect(undoAfterRestore(undo, [1])).toEqual({ ids: [2], text: "Dismissed 1 pending row" });
    expect(undoAfterRestore(undo, [1, 2])).toBeNull();
    expect(undoAfterRestore(null, [1])).toBeNull();
  });
});
