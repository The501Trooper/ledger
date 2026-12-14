import { describe, expect, it } from "vitest";
import { formatCents, formatTransfer, formatUsd, parseDollarsToCents } from "./money";

const MINUS = "−";

describe("formatCents (tables, DESIGN.md §3)", () => {
  it("uses U+2212 for expenses, explicit + for income, plain zero, no $", () => {
    expect(formatCents(-123456)).toBe(`${MINUS}1,234.56`);
    expect(formatCents(410500)).toBe("+4,105.00");
    expect(formatCents(0)).toBe("0.00");
    expect(formatCents(-5)).toBe(`${MINUS}0.05`);
  });

  it("can omit the plus sign for balances", () => {
    expect(formatCents(12345, { plus: false })).toBe("123.45");
    expect(formatCents(-12345, { plus: false })).toBe(`${MINUS}123.45`);
  });
});

describe("formatUsd (hero values)", () => {
  it("adds $ after the sign", () => {
    expect(formatUsd(123456)).toBe("$1,234.56");
    expect(formatUsd(-1250)).toBe(`${MINUS}$12.50`);
  });
});

describe("parseDollarsToCents", () => {
  it("parses user input to integer cents", () => {
    expect(parseDollarsToCents("1,234.56")).toBe(123456);
    expect(parseDollarsToCents("-$12.5")).toBe(-1250);
    expect(parseDollarsToCents("0.1")).toBe(10);
    expect(parseDollarsToCents("")).toBeNull();
    expect(parseDollarsToCents("abc")).toBeNull();
    expect(parseDollarsToCents("1.234")).toBeNull();
  });

  it("round-trips our own formatted output", () => {
    for (const cents of [-123456, 410500, 0, -5, 99]) {
      expect(parseDollarsToCents(formatCents(cents))).toBe(cents);
      expect(parseDollarsToCents(formatUsd(cents))).toBe(cents);
    }
  });
});

describe("formatTransfer (own-account moves, DESIGN.md §3)", () => {
  it("is unsigned with the ⇄ glyph", () => {
    expect(formatTransfer(-50000)).toBe("⇄ 500.00");
    expect(formatTransfer(123456)).toBe("⇄ 1,234.56");
  });
});

describe("formatRate / magnitudeChange", () => {
  it("formats savings rates and caps extreme negatives", async () => {
    const { formatRate } = await import("./money");
    expect(formatRate(0.312)).toBe("31%");
    expect(formatRate(-0.2)).toBe(`${MINUS}20%`);
    expect(formatRate(-34.8)).toBe(`< ${MINUS}100%`);
    expect(formatRate(null)).toBe("—");
  });
  it("compares magnitudes so more spending is positive", async () => {
    const { magnitudeChange } = await import("./money");
    expect(magnitudeChange(-8000, -5000)).toBeCloseTo(60);
    expect(magnitudeChange(-3943, -9858)).toBeLessThan(0);
    expect(magnitudeChange(-1, 0)).toBeNull();
  });
});

describe("formatDate (DESIGN.md §4)", () => {
  it("drops the year within the current year", async () => {
    const { formatDate } = await import("./money");
    const today = new Date(2026, 9, 9);
    expect(formatDate("2026-10-07", today)).toBe("10-07");
    expect(formatDate("2025-10-07", today)).toBe("2025-10-07");
  });
});
