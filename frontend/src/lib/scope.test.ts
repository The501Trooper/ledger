import { describe, expect, it } from "vitest";
import { gridUrl } from "./drill";
import { moveGroup, resolveScope, scopeLabel, scopeQuery, scopeValue } from "./scope";

const groups = [
  { id: 1, name: "Joint", is_default: true, sort: 0, account_ids: [1, 2] },
  { id: 2, name: "Pat", is_default: false, sort: 1, account_ids: [3] },
];

describe("resolveScope", () => {
  it("defaults to the default group", () => {
    expect(resolveScope({}, groups, true)).toEqual({ kind: "group", id: 1, name: "Joint" });
  });
  it("waits for the groups to load", () => {
    expect(resolveScope({}, [], false)).toBeNull();
    // an explicit account or All doesn't need them
    expect(resolveScope({ acct: "3" }, [], false)).toEqual({ kind: "account", id: 3 });
    expect(resolveScope({ grp: "all" }, [], false)).toEqual({ kind: "all" });
  });
  it("honours grp and acct", () => {
    expect(resolveScope({ grp: "2" }, groups, true)).toEqual({ kind: "group", id: 2, name: "Pat" });
    expect(resolveScope({ grp: "all" }, groups, true)).toEqual({ kind: "all" });
    expect(resolveScope({ acct: "3" }, groups, true)).toEqual({ kind: "account", id: 3 });
  });
  it("falls back to the default group when the URL names a deleted group", () => {
    expect(resolveScope({ grp: "9" }, groups, true)).toEqual({ kind: "group", id: 1, name: "Joint" });
    expect(resolveScope({ grp: "9" }, [groups[1]], true)).toEqual({ kind: "all" });
  });
  it("means All when there is no default group", () => {
    expect(resolveScope({}, [groups[1]], true)).toEqual({ kind: "all" });
  });
});

describe("scope helpers", () => {
  it("builds the API query", () => {
    expect(scopeQuery({ kind: "group", id: 2, name: "Pat" })).toEqual({ group_id: 2 });
    expect(scopeQuery({ kind: "account", id: 3 })).toEqual({ account_id: 3 });
    expect(scopeQuery({ kind: "all" })).toEqual({});
    expect(scopeQuery(null)).toEqual({});
  });
  it("encodes the picker value", () => {
    expect(scopeValue({ kind: "group", id: 2, name: "Pat" })).toBe("g:2");
    expect(scopeValue({ kind: "account", id: 3 })).toBe("a:3");
    expect(scopeValue({ kind: "all" })).toBe("all");
  });
  it("labels the scope", () => {
    expect(scopeLabel({ kind: "group", id: 2, name: "Pat" }, "Net worth")).toBe("Pat net worth");
    expect(scopeLabel({ kind: "all" }, "Net worth")).toBe("Net worth");
  });
});

describe("gridUrl under a group", () => {
  it("passes group_id and lets the group decide transfers", () => {
    const u = new URLSearchParams(gridUrl({ start: null, end: null, group_id: 1, moved_to_account_id: 3 }).split("?")[1]);
    expect(u.get("group_id")).toBe("1");
    expect(u.get("moved_to_account_id")).toBe("3");
    expect(u.has("transfer")).toBe(false);
    expect(u.get("status")).toBe("posted");
    expect(new URLSearchParams(gridUrl({ start: null, end: null, group_id: 1, moved: true }).split("?")[1]).get("moved")).toBe("1");
  });
});


describe("moveGroup", () => {
  const g = (id: number, sort: number) => ({ id, name: `G${id}`, is_default: false, sort, account_ids: [] });
  it("swaps the sort with the neighbour", () => {
    expect(moveGroup([g(1, 0), g(2, 1), g(3, 2)], 1, -1)).toEqual([{ id: 2, sort: 0 }, { id: 1, sort: 1 }]);
    expect(moveGroup([g(1, 0), g(2, 1)], 0, 1)).toEqual([{ id: 2, sort: 0 }, { id: 1, sort: 1 }]);
  });
  it("renumbers when sorts tie, and does nothing at the ends", () => {
    expect(moveGroup([g(1, 5), g(2, 5)], 1, -1)).toEqual([{ id: 2, sort: 0 }, { id: 1, sort: 1 }]);
    expect(moveGroup([g(1, 0), g(2, 1)], 0, -1)).toEqual([]);
    expect(moveGroup([g(1, 0), g(2, 1)], 1, 1)).toEqual([]);
  });
});
