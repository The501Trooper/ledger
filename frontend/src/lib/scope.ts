// Account-group scope for the analytics pages (FEAT-0016). A scope is a group, All
// accounts, or one account; with nothing chosen, the default group (else All).
import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { components } from "../api/schema";

export type AccountGroup = components["schemas"]["AccountGroupOut"];
export type Scope =
  | { kind: "group"; id: number; name: string }
  | { kind: "all" }
  | { kind: "account"; id: number };

export const GROUPS_CHANGED = "ledger:groups-changed";

/** The scope named by the URL (`grp` = group id or "all", `acct` = account id), or the
 * default group. Null until the groups have loaded, when the answer depends on them. */
export function resolveScope(
  params: { grp?: string | null; acct?: string | null },
  groups: AccountGroup[],
  loaded: boolean,
): Scope | null {
  if (params.acct) return { kind: "account", id: Number(params.acct) };
  if (params.grp === "all") return { kind: "all" };
  if (!loaded) return null;
  // A group that no longer exists falls back to the default group, like no choice at all.
  const g = (params.grp ? groups.find((x) => String(x.id) === params.grp) : undefined)
    ?? groups.find((x) => x.is_default);
  return g ? { kind: "group", id: g.id, name: g.name } : { kind: "all" };
}

export function scopeQuery(s: Scope | null): { group_id?: number; account_id?: number } {
  if (s?.kind === "group") return { group_id: s.id };
  if (s?.kind === "account") return { account_id: s.id };
  return {};
}

/** The picker's option value for a scope. */
export function scopeValue(s: Scope): string {
  return s.kind === "group" ? `g:${s.id}` : s.kind === "account" ? `a:${s.id}` : "all";
}

/** "Net worth" → "Joint net worth" under a group. */
export function scopeLabel(s: Scope | null, what: string): string {
  return s?.kind === "group" ? `${s.name} ${what.toLowerCase()}` : what;
}

let cache: AccountGroup[] | null = null;
let inflight: Promise<AccountGroup[]> | null = null;
let generation = 0; // bumped on every change, so an older response never wins
let failed = false; // the last read failed: pages show All accounts and say why

function fetchGroups(): Promise<AccountGroup[]> {
  if (inflight) return inflight;
  const gen = generation;
  const done = (groups: AccountGroup[], ok: boolean) => {
    if (gen !== generation) return fetchGroups(); // a change landed meanwhile: read again
    failed = !ok;
    cache = groups;
    inflight = null;
    return groups;
  };
  // A failed read falls back to no groups (All accounts) instead of leaving pages waiting.
  inflight = api.GET("/api/account-groups").then(
    ({ data, error }) => done(data ?? [], !error),
    () => done([], false),
  );
  return inflight;
}

/** Notify every page that groups changed (Settings › Accounts). */
export function notifyGroupsChanged() {
  cache = null;
  inflight = null;
  generation += 1;
  window.dispatchEvent(new Event(GROUPS_CHANGED));
}

/** The account groups, fetched once and shared; refetched after a change. */
export function useAccountGroups(): { groups: AccountGroup[]; loaded: boolean } {
  const [groups, setGroups] = useState<AccountGroup[] | null>(cache);
  useEffect(() => {
    let live = true;
    const load = () => void fetchGroups().then((g) => live && setGroups(g));
    if (cache === null) load();
    window.addEventListener(GROUPS_CHANGED, load);
    return () => {
      live = false;
      window.removeEventListener(GROUPS_CHANGED, load);
    };
  }, []);
  return { groups: groups ?? [], loaded: groups !== null };
}

/** The default group's id (undefined when there is none), for the nav counts. */
export async function defaultGroupId(): Promise<number | undefined> {
  const groups = cache ?? (await fetchGroups());
  return groups.find((g) => g.is_default)?.id;
}

/** True when the groups couldn't be loaded (pages fall back to All accounts). */
export function groupsFailed(): boolean {
  return failed;
}

/** Sort updates that move the group at `index` one place up (-1) or down (+1) in the
 * displayed order. Renumbers 0..n so equal sorts can't get stuck; only changes return. */
export function moveGroup(groups: AccountGroup[], index: number, dir: -1 | 1): { id: number; sort: number }[] {
  const to = index + dir;
  if (to < 0 || to >= groups.length) return [];
  const order = [...groups];
  [order[index], order[to]] = [order[to], order[index]];
  return order.flatMap((g, i) => (g.sort === i ? [] : [{ id: g.id, sort: i }]));
}
