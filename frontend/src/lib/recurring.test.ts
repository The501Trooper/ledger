import { describe, expect, it } from "vitest";
import { amountPatch, amountText, cadenceLabel, flagsFor, signedCents, splitByKind, upcoming, type SeriesLike } from "./recurring";

const s = (o: Partial<SeriesLike>): SeriesLike => ({
  id: 1, name: "X", state: "detected", next_expected_date: "2026-10-12", late_days: null, missed: false, ended: false,
  price_change_from: null, price_change_to: null, ...o,
});

describe("upcoming (Dashboard · next 14 days)", () => {
  const today = new Date(2026, 9, 9);
  it("keeps due-soon and late series, late first, and drops dismissed, missed and far ones", () => {
    const list = [
      s({ id: 1, next_expected_date: "2026-10-20" }),
      s({ id: 2, next_expected_date: "2026-10-01", late_days: 8 }),
      s({ id: 3, next_expected_date: "2026-10-30" }), // beyond 14 days
      s({ id: 4, state: "dismissed", next_expected_date: "2026-10-10" }),
      s({ id: 5, missed: true, next_expected_date: "2026-08-01", late_days: 60 }),
      s({ id: 6, next_expected_date: "2026-10-23" }), // exactly 14 days
      s({ id: 7, ended: true, next_expected_date: "2025-01-01" }),
    ];
    expect(upcoming(list, today, 14).map((x) => x.id)).toEqual([2, 1, 6]);
  });
});

describe("flagsFor (DESIGN.md §8 Recurring)", () => {
  it("names price changes with direction by magnitude, missed and late", () => {
    expect(flagsFor(s({ price_change_from: -2503, price_change_to: -2938 }))).toEqual([
      { tone: "warn", text: "▲ price change" },
    ]);
    expect(flagsFor(s({ price_change_from: -2938, price_change_to: -2503 }))[0].text).toBe("▼ price change");
    expect(flagsFor(s({ missed: true, late_days: 40 }))).toEqual([{ tone: "neg", text: "! missed" }]);
    expect(flagsFor(s({ late_days: 3 }))).toEqual([{ tone: "warn", text: "late 3 d" }]);
    expect(flagsFor(s({ ended: true }))).toEqual([{ tone: "muted", text: "ended" }]);
  });
  it("labels cadences", () => {
    expect(cadenceLabel("biweekly")).toBe("every 2 weeks");
    expect(cadenceLabel("yearly")).toBe("annual");
  });
});

describe("income, ranges and editing (FEAT-0009)", () => {
  const MINUS = "−";
  it("splits income from charges, keeping order", () => {
    const xs = [{ id: 1, kind: "charge" }, { id: 2, kind: "income" }, { id: 3, kind: "charge" }];
    const { income, charges } = splitByKind(xs);
    expect([income.map((x) => x.id), charges.map((x) => x.id)]).toEqual([[2], [1, 3]]);
  });
  it("shows an exact amount, or a range with the typical amount", () => {
    expect(amountText({ expected_cents: -9500, min_cents: -9500, max_cents: -9500 })).toBe(`${MINUS}95.00`);
    expect(amountText({ expected_cents: -9500, min_cents: -9500, max_cents: -8000 })).toBe(`${MINUS}80.00 to ${MINUS}95.00 (typ ${MINUS}95.00)`);
    expect(amountText({ expected_cents: 200000, min_cents: 190000, max_cents: 210000 })).toBe("+1,900.00 to +2,100.00 (typ +2,000.00)");
  });
  it("hides a range that is only rounding noise", () => {
    expect(amountText({ expected_cents: 236337, min_cents: 236336, max_cents: 236338 })).toBe("+2,363.37");
    expect(amountText({ expected_cents: -652, min_cents: -652, max_cents: -651 })).toBe(`${MINUS}6.52`);
  });
  it("turns what you type into a signed amount", () => {
    expect(signedCents("95", "charge")).toBe(-9500);
    expect(signedCents("$2,000.50", "income")).toBe(200050);
    expect(signedCents("-95", "income")).toBe(9500); // the switch decides the sign
    expect(signedCents("abc", "charge")).toBeNull();
    expect(signedCents("0", "charge")).toBeNull();
  });
  it("labels semi-monthly", () => {
    expect(cadenceLabel("semimonthly")).toBe("twice a month");
  });
});

describe("amountPatch (review: an untouched amount stays detected)", () => {
  const init = { ranged: true, amount: "95.00", low: "80.00", high: "95.00" };
  it("sends nothing when the amount fields weren't changed", () => {
    expect(amountPatch(init, { ...init }, "charge")).toEqual({});
  });
  it("sends an exact amount and clears a range", () => {
    expect(amountPatch(init, { ...init, ranged: false, amount: "90" }, "charge"))
      .toEqual({ amount_cents: -9000, min_cents: null, max_cents: null });
  });
  it("sends a range, with the typical amount only when given", () => {
    expect(amountPatch(init, { ...init, high: "120", amount: "" }, "charge"))
      .toEqual({ min_cents: -8000, max_cents: -12000, amount_cents: null });
  });
  it("is null when an amount can't be read", () => {
    expect(amountPatch(init, { ...init, ranged: false, amount: "abc" }, "charge")).toBeNull();
  });
});
