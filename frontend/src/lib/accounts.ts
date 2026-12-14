import { useSyncExternalStore } from "react";
import type { Account } from "../api/client";

const ABBR: Record<Account["kind"], string> = { checking: "CHK", savings: "SAV", credit: "CC", external: "↗", liability: "LN" };

/** How accounts are labelled across the app, a shared setting (Sidebar, /api/settings/display):
 * "CHK ··8101", "Checking", or "Checking ··8101". */
export type AccountLabelMode = "number" | "name" | "both";

let mode: AccountLabelMode = "name";
const listeners = new Set<() => void>();

export function getAccountLabelMode(): AccountLabelMode {
  return mode;
}

export function setAccountLabelMode(m: AccountLabelMode) {
  if (m === mode) return;
  mode = m;
  listeners.forEach((f) => f());
}

/** Re-render when the setting changes. */
export function useAccountLabelMode(): AccountLabelMode {
  return useSyncExternalStore(
    (f) => {
      listeners.add(f);
      return () => listeners.delete(f);
    },
    () => mode,
  );
}

type Labelled = Pick<Account, "kind" | "last4"> & { name?: string };

/** "CHK ··8101" (DESIGN.md §3), the account's name, or both, by the shared setting. A row
 * that doesn't carry a name falls back to the number. */
export function accountLabel(a: Labelled | undefined, m: AccountLabelMode = mode): string {
  if (!a) return "?";
  const number = a.last4 ? `${ABBR[a.kind]} ··${a.last4}` : ABBR[a.kind];
  if (m === "number" || !a.name) return number;
  return m === "name" || !a.last4 ? a.name : `${a.name} ··${a.last4}`;
}

/** Pickers always show both, so choosing is never a guess. */
export const accountOption = (a: Pick<Account, "name" | "last4">) => (a.last4 ? `${a.name} ··${a.last4}` : a.name);

/** Hover text with everything, for tight columns that show only part. */
export const accountTitle = (a: Labelled | undefined) =>
  a ? `${a.name ?? ""} · ${ABBR[a.kind]}${a.last4 ? ` ··${a.last4}` : ""}` : "";
