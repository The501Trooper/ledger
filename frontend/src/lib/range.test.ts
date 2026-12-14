import { describe, expect, it } from "vitest";
import { gridUrl } from "./drill";
import { compareLabel, compareRange, monthBounds, monthsIn, presetRange, previousRange } from "./range";

const today = new Date(2026, 9, 9); // 2026-10-09 (local)

describe("presetRange", () => {
  it("covers the usual presets relative to today", () => {
    expect(presetRange("mtd", today)).toEqual({ start: "2026-10-01", end: "2026-10-09" });
    expect(presetRange("last_month", today)).toEqual({ start: "2026-09-01", end: "2026-09-30" });
    expect(presetRange("3m", today)).toEqual({ start: "2026-08-01", end: "2026-10-09" });
    expect(presetRange("ytd", today)).toEqual({ start: "2026-01-01", end: "2026-10-09" });
    expect(presetRange("12m", today)).toEqual({ start: "2025-11-01", end: "2026-10-09" });
    expect(presetRange("all", today)).toEqual({ start: null, end: null });
  });

  it("handles year and month edges", () => {
    const jan = new Date(2026, 0, 15);
    expect(presetRange("last_month", jan)).toEqual({ start: "2025-12-01", end: "2025-12-31" });
    expect(presetRange("3m", jan)).toEqual({ start: "2025-11-01", end: "2026-01-15" });
    expect(presetRange("last_month", new Date(2024, 2, 31))).toEqual({ start: "2024-02-01", end: "2024-02-29" });
  });
});

describe("previousRange", () => {
  it("compares month-aligned ranges with the whole previous months", () => {
    expect(previousRange({ start: "2026-10-01", end: "2026-10-09" })).toEqual({ start: "2026-09-01", end: "2026-09-30" });
    expect(previousRange({ start: "2026-08-01", end: "2026-10-09" })).toEqual({ start: "2026-05-01", end: "2026-07-31" });
    expect(previousRange({ start: "2026-01-01", end: "2026-01-31" })).toEqual({ start: "2025-12-01", end: "2025-12-31" });
  });

  it("uses an equal number of days otherwise, and nothing for all time", () => {
    expect(previousRange({ start: "2026-10-05", end: "2026-10-09" })).toEqual({ start: "2026-09-30", end: "2026-10-04" });
    expect(previousRange({ start: null, end: null })).toBeNull();
  });
});

describe("months", () => {
  it("lists months in a range and their bounds", () => {
    expect(monthsIn({ start: "2025-11-20", end: "2026-02-01" })).toEqual(["2025-11", "2025-12", "2026-01", "2026-02"]);
    expect(monthBounds("2024-02")).toEqual({ start: "2024-02-01", end: "2024-02-29" });
  });
});

describe("gridUrl (drill-down, DESIGN.md §6)", () => {
  it("builds a Grid link of counted rows for the clicked dimension", () => {
    expect(gridUrl({ start: "2026-10-01", end: "2026-10-09", category_group_id: 3, from: "spending" })).toBe(
      "/review/grid?transfer=0&status=posted&start=2026-10-01&end=2026-10-09&category_group_id=3&from=spending",
    );
    expect(gridUrl({ start: null, end: null, uncategorized: true, account_id: 2 })).toBe(
      "/review/grid?transfer=0&status=posted&account_id=2&uncategorized=1",
    );
  });
});

describe("gridUrl kind / no_payee (review finding)", () => {
  it("carries the income/spending side and the no-payee merchant filter", () => {
    expect(gridUrl({ start: null, end: null, kind: "spending", normalized_key: "AMAZON", no_payee: true })).toBe(
      "/review/grid?transfer=0&status=posted&normalized_key=AMAZON&no_payee=1&kind=spending",
    );
  });
});

describe("compareRange (BUG-0005)", () => {
  it("previous period is the existing rule", () => {
    const r = { start: "2026-08-01", end: "2026-10-10" };
    expect(compareRange(r, "prev")).toEqual(previousRange(r));
  });
  it("a year earlier keeps whole months for month-aligned ranges", () => {
    expect(compareRange({ start: "2026-10-01", end: "2026-10-10" }, "year")).toEqual({ start: "2025-10-01", end: "2025-10-31" });
    expect(compareRange({ start: "2026-01-01", end: "2026-10-10" }, "year")).toEqual({ start: "2025-01-01", end: "2025-10-31" });
  });
  it("a year earlier shifts other ranges by a year, clamping 29 Feb", () => {
    expect(compareRange({ start: "2024-02-10", end: "2024-02-29" }, "year")).toEqual({ start: "2023-02-10", end: "2023-02-28" });
  });
  it("needs both ends", () => {
    expect(compareRange({ start: null, end: null }, "year")).toBeNull();
  });
  it("labels the comparison", () => {
    expect(compareLabel("prev")).toBe("previous period");
    expect(compareLabel("year")).toBe("a year earlier");
  });
});
