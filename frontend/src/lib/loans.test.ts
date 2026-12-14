import { describe, expect, it } from "vitest";
import { formatApr, parseApr, parseOwed } from "./loans";

describe("parseOwed", () => {
  it("positive dollars become negative cents", () => {
    expect(parseOwed("1,234.56")).toBe(-123456);
    expect(parseOwed("$100")).toBe(-10000);
    expect(parseOwed("0")).toBe(0);
  });
  it("rejects blanks, junk and negatives", () => {
    expect(parseOwed("")).toBeNull();
    expect(parseOwed("abc")).toBeNull();
    expect(parseOwed("-5.00")).toBeNull();
  });
});

describe("APR", () => {
  it("formats basis points", () => {
    expect(formatApr(649)).toBe("6.49%");
    expect(formatApr(500)).toBe("5.00%");
  });
  it("parses percent text to basis points", () => {
    expect(parseApr("6.49")).toBe(649);
    expect(parseApr("6.49%")).toBe(649);
    expect(parseApr("5")).toBe(500);
    expect(parseApr("")).toBeNull();
    expect(parseApr("x")).toBeNull();
    expect(parseApr("-1")).toBeNull();
  });
});
