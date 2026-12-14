// Global scope (account group, All accounts or one account; FEAT-0016) + Range filters for
// the analytics pages (DESIGN.md §5): URL query params mirrored to localStorage, so they
// persist across Dashboard, Spending and Cash flow.
import { useCallback, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api, type Account } from "../api/client";
import { accountOption } from "./accounts";
import { PRESETS, compareLabel, presetRange, type Compare, type Preset, type Range } from "./range";
import { groupsFailed, resolveScope, scopeQuery, scopeValue, useAccountGroups, type AccountGroup, type Scope } from "./scope";

const KEY = "ledger.filters";
interface Stored {
  cmp?: string;
  grp?: string;
  acct?: string;
  range?: string;
  start?: string;
  end?: string;
}

function readStored(): Stored {
  try {
    return JSON.parse(localStorage.getItem(KEY) ?? "{}") as Stored;
  } catch {
    return {};
  }
}

export function useGlobalFilters(defaultPreset: Preset = "12m") {
  const [params, setParams] = useSearchParams();
  // Links without filters keep the stored choice. Read it synchronously so the first fetch
  // already uses it (no default-then-restored double fetch); keys in the URL always win.
  const [stored] = useState(readStored);
  const get = (k: keyof Stored) => params.get(k) ?? (params.has("range") ? null : stored[k] ?? null);
  useEffect(() => {
    if (params.has("range")) return;
    setParams((p) => {
      const n = new URLSearchParams(p);
      for (const [k, v] of Object.entries(stored)) if (v && !n.has(k)) n.set(k, v);
      return n;
    }, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- mirror once on mount
  }, []);

  const preset = (get("range") as Preset | null) ?? defaultPreset;
  // What ranges are compared with (BUG-0005): the period just before, or a year earlier.
  const compare: Compare = get("cmp") === "year" ? "year" : "prev";
  const grp = get("grp");
  const acct = get("acct");
  const { groups, loaded } = useAccountGroups();
  // Null until the groups load (when the default group decides); pages wait for it.
  const scope: Scope | null = useMemo(() => resolveScope({ grp, acct }, groups, loaded), [grp, acct, groups, loaded]);
  const defaultScope = useMemo(() => resolveScope({}, groups, loaded), [groups, loaded]);
  const scopeIsDefault = scope === null || defaultScope === null || scopeValue(scope) === scopeValue(defaultScope);
  const accountId = scope?.kind === "account" ? scope.id : null;
  const query = useMemo(() => scopeQuery(scope), [scope]); // stable for effect deps
  const customStart = get("start");
  const customEnd = get("end");
  const range: Range = useMemo(
    () => (preset === "custom" ? { start: customStart, end: customEnd } : presetRange(preset)),
    [preset, customStart, customEnd],
  );

  const update = useCallback((patch: Stored) => {
    setParams((p) => {
      const n = new URLSearchParams(p);
      for (const [k, v] of Object.entries(patch)) {
        if (v) n.set(k, v);
        else n.delete(k);
      }
      try {
        localStorage.setItem(KEY, JSON.stringify({
          cmp: n.get("cmp") ?? undefined, grp: n.get("grp") ?? undefined, acct: n.get("acct") ?? undefined, range: n.get("range") ?? undefined,
          start: n.get("start") ?? undefined, end: n.get("end") ?? undefined,
        }));
      } catch {
        // storage unavailable: the URL still carries the filters
      }
      return n;
    }, { replace: true });
  }, [setParams]);

  return {
    preset,
    accountId,
    scope,
    /** group_id / account_id for API calls; {} for All accounts. */
    query,
    groups,
    scopeIsDefault,
    range,
    compare,
    setCompare: (c: Compare) => update({ cmp: c === "year" ? "year" : undefined }),
    isDefault: preset === defaultPreset && scopeIsDefault, // the compare choice is checked where shown
    setPreset: (p: Preset) => {
      if (p === "custom") {
        const r = presetRange(preset === "custom" ? "12m" : preset);
        update({ range: p, start: range.start ?? r.start ?? undefined, end: range.end ?? r.end ?? undefined });
      } else update({ range: p, start: undefined, end: undefined });
    },
    setCustom: (start: string, end: string) => update({ range: "custom", start, end }),
    /** From the picker: "g:<id>", "all" or "a:<id>". */
    setScope: (v: string) => {
      if (v.startsWith("a:")) update({ acct: v.slice(2), grp: undefined });
      else update({ acct: undefined, grp: v === "all" ? "all" : v.slice(2) });
    },
  };
}

export function useAccounts(): Account[] {
  const [accounts, setAccounts] = useState<Account[]>([]);
  useEffect(() => {
    void api.GET("/api/accounts").then(({ data }) => data && setAccounts(data));
  }, []);
  return accounts;
}

/** Account + Range controls for the page topbar. A dot marks a non-default filter. */
export function GlobalFilterBar({ f, accounts, accountOnly, compare }: {
  f: ReturnType<typeof useGlobalFilters>;
  accounts: Account[];
  /** Pages that compare with another period (Dashboard, Spending) offer the choice. */
  compare?: boolean;
  /** The Dashboard is fixed to month-to-date + 12 months, so it shows only Account. */
  accountOnly?: boolean;
}) {
  return (
    <span className="global-filters">
      <ScopePicker f={f} accounts={accounts} />
      {compare && (
        <select aria-label="Compare with" value={f.compare} title="What the figures are compared with"
          onChange={(e) => f.setCompare(e.target.value as Compare)}>
          <option value="prev">vs {compareLabel("prev")}</option>
          <option value="year">vs {compareLabel("year")}</option>
        </select>
      )}
      {!accountOnly && <select value={f.preset} onChange={(e) => f.setPreset(e.target.value as Preset)}>
        {PRESETS.map((p) => <option key={p.value} value={p.value}>{p.label}</option>)}
      </select>}
      {!accountOnly && f.preset === "custom" && (
        <>
          <input type="date" value={f.range.start ?? ""} onChange={(e) => f.setCustom(e.target.value, f.range.end ?? e.target.value)} />
          <input type="date" value={f.range.end ?? ""} onChange={(e) => f.setCustom(f.range.start ?? e.target.value, e.target.value)} />
        </>
      )}
      {((accountOnly ? !f.scopeIsDefault : !f.isDefault) || (compare && f.compare !== "prev")) && <span className="filter-dot" title="Filters differ from the default" />}
    </span>
  );
}

/** Groups first (★ the default), then All accounts, then single accounts (FEAT-0016).
 * `groupsOnly` leaves out single accounts (Budgets belong to a group or to All). */
export function ScopePicker({ f, accounts, groupsOnly }: {
  f: { scope: Scope | null; groups: AccountGroup[]; setScope: (v: string) => void };
  accounts: Account[];
  groupsOnly?: boolean;
}) {
  return (
    <>
    {groupsFailed() && (
      <span className="warn-text" role="img" aria-label="Account groups unavailable"
        title="Couldn't load the account groups, so they're not offered. Reload to try again.">! groups unavailable</span>
    )}
    <select aria-label="Accounts" value={f.scope ? scopeValue(f.scope) : ""} disabled={!f.scope}
      onChange={(e) => f.setScope(e.target.value)}>
      {!f.scope && <option value="">…</option>}
      {f.groups.map((g) => <option key={g.id} value={`g:${g.id}`}>{g.is_default ? "★ " : ""}{g.name}</option>)}
      <option value="all">All accounts</option>
      {!groupsOnly && accounts.filter((a) => a.kind !== "external").map((a) => (
        <option key={a.id} value={`a:${a.id}`}>{accountOption(a)}</option>
      ))}
    </select>
    </>
  );
}
