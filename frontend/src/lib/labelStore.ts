// Payees, categories and tags, shared by every picker on the page. Loaded once and
// reloaded after any create/rename/delete so all comboboxes see the same lists.
import { useEffect, useMemo, useSyncExternalStore } from "react";
import { api, errorText, type CategoryGroup, type Payee, type Tag } from "../api/client";
import type { Option } from "./fuzzy";
import { categoryLabel, flattenCategories } from "./labels";

interface LabelData {
  loaded: boolean;
  payees: Payee[];
  groups: CategoryGroup[];
  tags: Tag[];
}

let data: LabelData = { loaded: false, payees: [], groups: [], tags: [] };
let inflight: Promise<void> | null = null;
const listeners = new Set<() => void>();

function subscribe(fn: () => void) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export async function reloadLabels(): Promise<void> {
  const [p, c, t] = await Promise.all([
    api.GET("/api/payees"), api.GET("/api/categories"), api.GET("/api/tags"),
  ]);
  data = {
    loaded: true,
    payees: p.data ?? data.payees,
    groups: c.data ?? data.groups,
    tags: t.data ?? data.tags,
  };
  listeners.forEach((l) => l());
}

/** Create and return the new id; throws with the API's message on failure. */
export async function createPayee(name: string): Promise<number> {
  const { data: d, error } = await api.POST("/api/payees", { body: { name } });
  if (error || !d) throw new Error(errorText(error));
  await reloadLabels();
  return d.id;
}

export async function createTag(name: string): Promise<number> {
  const { data: d, error } = await api.POST("/api/tags", { body: { name } });
  if (error || !d) throw new Error(errorText(error));
  await reloadLabels();
  return d.id;
}

export async function createCategory(groupId: number, name: string): Promise<number> {
  const { data: d, error } = await api.POST("/api/categories", { body: { group_id: groupId, name } });
  if (error || !d) throw new Error(errorText(error));
  await reloadLabels();
  return d.id;
}

export function useLabelData() {
  const snap = useSyncExternalStore(subscribe, () => data);
  useEffect(() => {
    if (!snap.loaded && !inflight) inflight = reloadLabels().finally(() => (inflight = null));
  }, [snap.loaded]);
  return useMemo(() => {
    const payeeName = new Map(snap.payees.map((p) => [p.id, p.name]));
    const tagName = new Map(snap.tags.map((t) => [t.id, t.name]));
    const categoryName = new Map<number, string>();
    for (const g of snap.groups) {
      for (const c of g.categories ?? []) categoryName.set(c.id, categoryLabel(g.name, c.name));
    }
    const payeeOptions: Option[] = snap.payees.map((p) => ({ id: p.id, label: p.name, usage: p.usage ?? 0 }));
    const tagOptions: Option[] = snap.tags.map((t) => ({ id: t.id, label: t.name, usage: t.usage ?? 0 }));
    return {
      ...snap,
      payeeName,
      tagName,
      categoryName,
      payeeOptions,
      tagOptions,
      categoryOptions: (keepId?: number | null) => flattenCategories(snap.groups, keepId),
    };
  }, [snap]);
}

/** Where `+ Create` puts a typed category: "Food/Coffee" or "Food › Coffee" goes into the
 * existing group Food; a plain name becomes a standalone category (its own group). */
export function parseCategoryText(
  text: string,
  groups: CategoryGroup[],
): { groupId: number | null; groupName: string; name: string } {
  const m = /^(.+?)\s*(?:\/|›|>)\s*(.+)$/.exec(text.trim());
  if (m) {
    const g = groups.find((x) => x.name.toLowerCase() === m[1].trim().toLowerCase());
    if (g) return { groupId: g.id, groupName: g.name, name: m[2].trim() };
  }
  return { groupId: null, groupName: text.trim(), name: text.trim() };
}

export async function createCategoryFromText(text: string): Promise<number> {
  const { groupId, groupName, name } = parseCategoryText(text, data.groups);
  if (groupId !== null) return createCategory(groupId, name);
  const { data: g, error } = await api.POST("/api/category-groups", {
    body: { name: groupName, kind: "expense" },
  });
  if (error || !g) throw new Error(errorText(error));
  return createCategory(g.id, name);
}
