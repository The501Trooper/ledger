import { describe, expect, it } from "vitest";
import { GO, chordTarget, paletteMatches, type PaletteItem } from "./keys";

describe("G-key chords (DESIGN.md §7)", () => {
  it("G then a letter within 1.5 s navigates", () => {
    expect(chordTarget({ key: "g", at: 1000 }, "d", 1500)).toBe("/dashboard");
    expect(chordTarget({ key: "g", at: 1000 }, "E", 1200)).toBe("/recurring");
    expect(chordTarget({ key: "g", at: 1000 }, ",", 1200)).toBe("/accounts");
  });
  it("ignores late, unknown or unprefixed keys", () => {
    expect(chordTarget({ key: "g", at: 1000 }, "d", 2600)).toBeNull();
    expect(chordTarget({ key: "g", at: 1000 }, "z", 1100)).toBeNull();
    expect(chordTarget({ key: "x", at: 1000 }, "d", 1100)).toBeNull();
    expect(chordTarget(null, "d", 1100)).toBeNull();
  });
  it("covers every page in the design's map", () => {
    expect(Object.keys(GO).sort()).toEqual([",", "b", "c", "d", "e", "g", "i", "r", "s", "u"]);
  });
});

describe("paletteMatches", () => {
  const items: PaletteItem[] = [
    { id: "p:/budgets", label: "Budgets", hint: "G G" },
    { id: "p:/balances", label: "Balances", hint: "G B" },
    { id: "c:backup", label: "Backup now" },
  ];
  it("lists everything for an empty query and ranks prefix matches", () => {
    expect(paletteMatches("", items).map((i) => i.id)).toEqual(["p:/budgets", "p:/balances", "c:backup"]);
    expect(paletteMatches("ba", items).map((i) => i.id)).toEqual(["p:/balances", "c:backup"]);
    expect(paletteMatches("now", items).map((i) => i.id)).toEqual(["c:backup"]);
  });
});

describe("isTypingTarget (BUG-0012)", async () => {
  const { isTypingTarget } = await import("./keys");
  const el = (tagName: string, type = "", isContentEditable = false) =>
    ({ tagName, type, isContentEditable }) as unknown as EventTarget;
  it("is true in text fields, false on checkboxes, radios and buttons", () => {
    expect(isTypingTarget(el("INPUT", "text"))).toBe(true);
    expect(isTypingTarget(el("TEXTAREA"))).toBe(true);
    expect(isTypingTarget(el("SELECT"))).toBe(true);
    expect(isTypingTarget(el("DIV", "", true))).toBe(true);
    expect(isTypingTarget(el("INPUT", "checkbox"))).toBe(false);
    expect(isTypingTarget(el("INPUT", "radio"))).toBe(false);
    expect(isTypingTarget(el("BUTTON"))).toBe(false);
    expect(isTypingTarget(null)).toBe(false);
  });
});
