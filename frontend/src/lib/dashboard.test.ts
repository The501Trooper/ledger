import { describe, expect, it } from "vitest";
import { msUntilMidnight, pastAverage, staleAccounts } from "./dashboard";

const m = (month: string, count: number, spending_cents: number) => ({ month, count, income_cents: 0, spending_cents });

describe("pastAverage", () => {
  it("divides only by months since the first data, excluding this month", () => {
    const months = [m("2026-05", 0, 0), m("2026-06", 0, 0), m("2026-07", 3, -300), m("2026-08", 0, 0), m("2026-09", 2, -600), m("2026-10", 1, -50)];
    // Jul, Aug (a real empty month once data started), Sep
    expect(pastAverage(months, "2026-10", "spending_cents")).toBe(-300);
  });
  it("is 0 with no past data", () => {
    expect(pastAverage([m("2026-10", 1, -50)], "2026-10", "spending_cents")).toBe(0);
  });
});

describe("msUntilMidnight", () => {
  it("counts to the next local midnight", () => {
    expect(msUntilMidnight(new Date(2026, 9, 10, 23, 59, 0))).toBe(60_000);
  });
});


describe("staleAccounts", () => {
  const acc = (id: number, kind: string, name: string) => ({ id, kind, name, last4: String(id).padStart(4, "0") });
  const cov = (account_id: number, end: string | null) => ({
    account_id, ranges: end ? [{ start: "2026-01-01", end }] : [], gaps: [], next_export_from: end,
  });
  const today = new Date(2026, 9, 20); // 20 Oct 2026

  it("lists tracked accounts whose newest data is more than N days old, oldest first", () => {
    const got = staleAccounts(
      [cov(1, "2026-10-15"), cov(2, "2026-10-01"), cov(3, "2026-09-01"), cov(4, "2026-09-01")],
      [acc(1, "checking", "Checking"), acc(2, "savings", "Savings"), acc(3, "credit", "Card"), acc(4, "external", "Sam")],
      today,
      10,
    );
    expect(got.map((s) => [s.account.name, s.days])).toEqual([["Card", 49], ["Savings", 19]]);
  });

  it("ignores accounts with no data yet", () => {
    expect(staleAccounts([cov(1, null)], [acc(1, "checking", "Checking")], today, 10)).toEqual([]);
  });
});
