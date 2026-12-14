import { describe, expect, it } from "vitest";
import { fromField } from "./review";

describe("fromField", () => {
  const ev = (tagName: string, type = "") => ({ target: { tagName, type, isContentEditable: false } }) as unknown as KeyboardEvent;
  it("treats checkboxes as not typing, so Ctrl+Z still undoes (review of BUG-0012)", () => {
    expect(fromField(ev("INPUT", "checkbox"))).toBe(false);
    expect(fromField(ev("INPUT", "text"))).toBe(true);
    expect(fromField(ev("TEXTAREA"))).toBe(true);
  });
});
