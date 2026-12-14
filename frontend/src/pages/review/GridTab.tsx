import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router-dom";
import {
  api, errorText, type Account, type LabelIn, type Snapshot, type Totals, type Transaction,
} from "../../api/client";
import Combobox from "../../components/Combobox";
import ErrorBox from "../../components/ErrorBox";
import { CategoryPicker, PayeePicker, TagPicker } from "../../components/LabelPickers";
import SplitDialog from "../../components/SplitDialog";
import { splitSummary, type Part } from "../../lib/splits";
import UndoBar from "../../components/UndoBar";
import { accountLabel, accountOption, accountTitle } from "../../lib/accounts";
import { useLabelData } from "../../lib/labelStore";
import { LABEL_STATE, skippedNote, type LabelState } from "../../lib/labels";
import { formatCents, formatTransfer, parseDollarsToCents, signClass } from "../../lib/money";
import { fromField, notifyLabelsChanged } from "../../lib/review";
import { reconcileSelection } from "../../lib/selection";
import { useAccountGroups } from "../../lib/scope";

const PAGE = 200;
const FROM: Record<string, { to: string; label: string }> = {
  dashboard: { to: "/dashboard", label: "Dashboard" },
  spending: { to: "/spending", label: "Spending" },
  "cash-flow": { to: "/cash-flow", label: "Cash flow" },
  balances: { to: "/balances", label: "Balances" },
  budgets: { to: "/budgets", label: "Budgets" },
  recurring: { to: "/recurring", label: "Recurring" },
};
type SortKey = "date" | "amount" | "description" | "payee";
type Field = "payee" | "category" | "tags" | "note";

/** Filters live in the URL so drill-downs and reloads keep them. */
function useFilters() {
  const [params, setParams] = useSearchParams();
  const get = (k: string) => params.get(k) ?? "";
  const num = (k: string) => (params.get(k) ? Number(params.get(k)) : null);
  const set = useCallback(
    (patch: Record<string, string | number | null>) =>
      setParams((p) => {
        const next = new URLSearchParams(p);
        for (const [k, v] of Object.entries(patch)) {
          if (v === null || v === "") next.delete(k);
          else next.set(k, String(v));
        }
        if (!("offset" in patch)) next.delete("offset");
        return next;
      }, { replace: true }),
    [setParams],
  );
  return { params, get, num, set };
}

/** The list query for a URL query string (shared by the page load and Ctrl+A). */
function queryFor(key: string) {
  const p = new URLSearchParams(key);
  const n = (k: string) => (p.get(k) ? Number(p.get(k)) : undefined);
  const b = (k: string) => (p.get(k) ? p.get(k) === "1" : undefined);
  const query = {
    q: p.get("q") || undefined,
    account_id: n("account_id"),
    group_id: n("group_id"),
    moved_to_account_id: n("moved_to_account_id"),
    moved: b("moved"),
    label_state: (p.get("label_state") || undefined) as LabelState | undefined,
    category_id: n("category_id"),
    uncategorized: b("uncategorized"),
    payee_id: n("payee_id"),
    tag_id: n("tag_id"),
    amount_min: n("amount_min"),
    amount_max: n("amount_max"),
    normalized_key: p.get("normalized_key") || undefined,
    recurring_series_id: n("recurring_series_id"),
    category_group_id: n("category_group_id"),
    no_payee: b("no_payee"),
    kind: (p.get("kind") || undefined) as "income" | "spending" | undefined,
    start: p.get("start") || undefined,
    end: p.get("end") || undefined,
    status: (p.get("status") || undefined) as "pending" | "posted" | undefined,
    transfer: b("transfer"),
    sort: (p.get("sort") || "date") as SortKey,
    dir: (p.get("dir") || "desc") as "asc" | "desc",
    sort2: (p.get("sort2") || undefined) as SortKey | undefined,
    dir2: (p.get("dir2") || "asc") as "asc" | "desc",
    limit: PAGE,
    offset: n("offset") ?? 0,
  };
  return query;
}

/**
 * Review › Grid (DESIGN.md §5 data grid, §8 Grid): filterable, sortable, editable table with
 * multi-select bulk edit, per-row notes, undo, and a footer that sums the filtered set.
 */
export default function GridTab() {
  const labels = useLabelData();
  const { params, get, num, set } = useFilters();
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [rows, setRows] = useState<Transaction[]>([]);
  const [totals, setTotals] = useState<Totals | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [focus, setFocus] = useState(0);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [anchor, setAnchor] = useState<number | null>(null);
  const [editing, setEditing] = useState<{ id: number; field: Field } | null>(null);
  const [noteText, setNoteText] = useState("");
  // Undo restores labels, or (FEAT-0007) a split: the parts before it (null = unsplit).
  // A first split's undo unsplits and then restores the charge's own labels (category,
  // state, rule), which splitting had replaced.
  const [undo, setUndo] = useState<{ before: Snapshot[]; text: string; split?: { id: number; parts: Part[] | null } } | null>(null);
  const [splitting, setSplitting] = useState<Transaction | null>(null);
  const [busy, setBusy] = useState(false);
  const [search, setSearch] = useState(get("q"));
  const searchRef = useRef<HTMLInputElement>(null);
  const bulkPayee = useRef<HTMLInputElement>(null);
  const bulkCategory = useRef<HTMLInputElement>(null);
  const bulkTag = useRef<HTMLInputElement>(null);

  const sort = (get("sort") || "date") as SortKey;
  const dir = (get("dir") || "desc") as "asc" | "desc";
  const offset = num("offset") ?? 0;
  const queryKey = params.toString();

  useEffect(() => {
    void api.GET("/api/accounts").then(({ data }) => data && setAccounts(data));
  }, []);

  // Debounced search box → URL.
  useEffect(() => {
    const t = window.setTimeout(() => {
      if (search !== get("q")) set({ q: search });
    }, 250);
    return () => window.clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only the typed text drives this
  }, [search]);

  const load = useCallback(async () => {
    const query = queryFor(queryKey);
    const { data, error } = await api.GET("/api/transactions", { params: { query } });
    if (error) return setError(errorText(error));
    setError(null);
    setRows(data.items);
    setSelected((sel) => reconcileSelection(sel, data.items));
    setTotals(data.totals);
  }, [queryKey]);
  useEffect(() => {
    void load();
    setSelected(new Set());
    setFocus(0);
  }, [load]);

  const acctById = useMemo(() => new Map(accounts.map((a) => [a.id, a])), [accounts]);
  const { groups } = useAccountGroups();
  const focused = rows[Math.min(focus, rows.length - 1)];
  const targetIds = selected.size ? [...selected] : focused ? [focused.id] : [];
  const selectedSum = rows.filter((r) => selected.has(r.id)).reduce((n, r) => n + r.amount_cents, 0);
  const offPage = selected.size - rows.filter((r) => selected.has(r.id)).length;

  const apply = useCallback(
    async (ids: number[], body: Omit<LabelIn, "ids">, text: string) => {
      if (!ids.length || busy) return;
      setBusy(true);
      const { data, error } = await api.POST("/api/labels", { body: { ids, ...body } });
      setBusy(false);
      if (error || !data) return setError(errorText(error));
      setUndo({ before: data.before, text: text + skippedNote(data.skipped_split) });
      setEditing(null);
      (document.activeElement as HTMLElement | null)?.blur(); // so ⌘Z / J K work right away
      notifyLabelsChanged();
      await load();
    },
    [busy, load],
  );

  // Ctrl+A: every row matching the filters, across pages (DESIGN.md §5, FEAT-0013).
  const latestKey = useRef(queryKey);
  latestKey.current = queryKey;
  const selectAllFiltered = useCallback(async () => {
    const asked = queryKey;
    const { data, error } = await api.GET("/api/transactions", {
      params: { query: { ...queryFor(asked), limit: 1, offset: 0, with_ids: true } },
    });
    if (asked !== latestKey.current) return; // the filters changed meanwhile (BUG-0012)
    if (error || !data) return setError(errorText(error));
    if (data.all_ids_capped) {
      setSelected(new Set(rows.map((r) => r.id)));
      setError(`${data.total.toLocaleString()} rows match; Ctrl+A selects at most 10,000. Selected this page; narrow the filters to select them all.`);
      return;
    }
    setSelected(new Set(data.all_ids ?? rows.map((r) => r.id)));
  }, [queryKey, rows]);

  const doUndo = useCallback(async () => {
    if (!undo || busy) return;
    setBusy(true);
    const s = undo.split;
    let error: unknown = null;
    if (s?.parts) {
      ({ error } = await api.PUT("/api/transactions/{txn_id}/splits", { params: { path: { txn_id: s.id } }, body: { parts: s.parts } }));
    } else {
      if (s) ({ error } = await api.DELETE("/api/transactions/{txn_id}/splits", { params: { path: { txn_id: s.id } } }));
      if (!error && undo.before.length) ({ error } = await api.POST("/api/labels/restore", { body: { before: undo.before } }));
    }
    setBusy(false);
    if (error) return setError(errorText(error));
    setUndo(null);
    notifyLabelsChanged();
    await load();
  }, [busy, load, undo]);

  async function saveNote(id: number, note: string) {
    setEditing(null);
    const { error } = await api.PUT("/api/transactions/{txn_id}/note", {
      params: { path: { txn_id: id } }, body: { note },
    });
    if (error) return setError(errorText(error));
    await load();
  }

  const startEdit = useCallback((field: Field) => {
    if (selected.size) {
      ({ payee: bulkPayee, category: bulkCategory, tags: bulkTag, note: null })[field]?.current?.focus();
      return;
    }
    if (!focused) return;
    if (field === "note") setNoteText(focused.note ?? "");
    setEditing({ id: focused.id, field });
  }, [focused, selected.size]);

  const toggle = (id: number) =>
    setSelected((s) => {
      const n = new Set(s);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });

  function clickRow(i: number, e: React.MouseEvent) {
    setFocus(i);
    if (e.shiftKey && anchor !== null) {
      const [a, b] = [Math.min(anchor, i), Math.max(anchor, i)];
      setSelected(new Set(rows.slice(a, b + 1).map((r) => r.id)));
    } else if (e.metaKey || e.ctrlKey) {
      toggle(rows[i].id);
      setAnchor(i);
    } else {
      setAnchor(i);
    }
  }

  // Keys (DESIGN.md §5 data grid): ↑↓ J K row · ⇧↑↓ extend · x select · ⌘A all · P/C/T edit ·
  // N note · E mark reviewed · esc clear · ⌘Z undo · / search.
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      const k = e.key.toLowerCase();
      const mod = e.metaKey || e.ctrlKey;
      if (k === "escape") {
        if (editing) setEditing(null);
        else if (fromField(e)) (e.target as HTMLElement).blur();
        else setSelected(new Set());
        return;
      }
      if (fromField(e) || splitting) return; // the split dialog has the keyboard
      if (mod && k === "z") {
        e.preventDefault();
        void doUndo();
        return;
      }
      if (mod && k === "a") {
        e.preventDefault();
        void selectAllFiltered();
        return;
      }
      if (mod || e.altKey) return;
      const move = (d: number) => {
        const next = Math.min(Math.max(focus + d, 0), rows.length - 1);
        if (e.shiftKey && rows[next]) {
          setSelected((s) => new Set([...s, rows[focus].id, rows[next].id]));
        }
        setFocus(next);
      };
      if (k === "arrowdown" || k === "j") move(1);
      else if (k === "arrowup" || k === "k") move(-1);
      else if (k === "x" && focused) toggle(focused.id);
      else if (k === "p") startEdit("payee");
      else if (k === "c") startEdit("category");
      else if (k === "t") startEdit("tags");
      else if (k === "n") startEdit("note");
      else if (k === "e") void apply(targetIds, { state: "reviewed" }, `Marked ${targetIds.length} reviewed`);
      else if (k === "s" && focused && !focused.transfer_id && focused.status === "posted") setSplitting(focused);
      else if (k === "/") searchRef.current?.focus();
      else return;
      e.preventDefault();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  useEffect(() => {
    document.querySelector(".data-grid tr.focused")?.scrollIntoView({ block: "nearest" });
  }, [focus]);

  const sort2 = (get("sort2") || null) as SortKey | null;
  const dir2 = (get("dir2") || "asc") as "asc" | "desc";
  // Click sorts by one column; ⇧-click adds or flips a secondary sort (DESIGN.md §5).
  function sortBy(key: SortKey, shift: boolean) {
    const first = key === "date" || key === "amount" ? "desc" : "asc";
    if (shift && key !== sort) set({ sort2: key, dir2: sort2 === key ? (dir2 === "asc" ? "desc" : "asc") : first });
    else if (sort === key) set({ dir: dir === "asc" ? "desc" : "asc" });
    else set({ sort: key, dir: first, sort2: null, dir2: null });
  }
  const th = (key: SortKey, label: string, cls = "") => (
    <th className={`sortable ${cls}`} onClick={(e) => sortBy(key, e.shiftKey)}
      title="Click to sort · ⇧-click to add a secondary sort">
      {label}{sort === key ? (dir === "asc" ? " ↑" : " ↓") : ""}
      {sort2 === key && sort !== key ? <span className="muted">{dir2 === "asc" ? " ↑2" : " ↓2"}</span> : null}
    </th>
  );

  const amountFilter = (k: "amount_min" | "amount_max") => (
    <input className="num" style={{ width: 96 }} placeholder={k === "amount_min" ? "min" : "max"}
      defaultValue={num(k) !== null ? ((num(k) as number) / 100).toFixed(2) : ""}
      key={`${k}-${get(k)}`}
      onBlur={(e) => {
        const c = e.target.value.trim() ? parseDollarsToCents(e.target.value) : null;
        if (e.target.value.trim() && c === null) return setError("Not a valid amount");
        set({ [k]: c });
      }}
      onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()} />
  );

  const cell = (t: Transaction, field: Field, view: ReactNode) => {
    const isEditing = editing?.id === t.id && editing.field === field;
    if (!isEditing) {
      return (
        <td className={`editable ${field}`} onDoubleClick={() => {
          if (field === "note") setNoteText(t.note ?? "");
          setEditing({ id: t.id, field });
        }}>{view}</td>
      );
    }
    const close = (e: React.FocusEvent) => {
      if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setEditing(null);
    };
    const one = [t.id];
    return (
      <td className="editing" onBlur={field === "note" ? undefined : close}>
        {field === "payee" && (
          <PayeePicker autoFocus value={t.payee_id ?? null} onError={setError}
            onChange={(v) => void apply(one, { payee_id: v }, "Set payee")} />
        )}
        {field === "category" && (t.splits?.length ? (
          // A split charge's categories live on its parts (FEAT-0007).
          <button className="link" onClick={() => setSplitting(t)}>Edit split…</button>
        ) : (
          <span className="cell-split-row">
            <CategoryPicker autoFocus value={t.category_id ?? null} onError={setError}
              onChange={(v) => void apply(one, { category_id: v }, "Set category")} />
            {!t.transfer_id && t.status === "posted" && (
              <button className="link" title="Split across several categories (S)" onMouseDown={(e) => e.preventDefault()}
                onClick={() => setSplitting(t)}>Split…</button>
            )}
          </span>
        ))}
        {field === "tags" && (
          <TagPicker autoFocus value={t.tag_ids ?? []} onError={setError}
            onChange={(v) => {
              const cur = t.tag_ids ?? [];
              void apply(one, {
                add_tag_ids: v.filter((x) => !cur.includes(x)),
                remove_tag_ids: cur.filter((x) => !v.includes(x)),
              }, "Set tags");
            }} />
        )}
        {field === "note" && (
          <input autoFocus value={noteText} maxLength={1000} onChange={(e) => setNoteText(e.target.value)}
            onBlur={(e) => {
              // Escape cancels even if the browser blurs the field as it is removed (BUG-0004).
              if (e.currentTarget.dataset.cancelled !== "1") void saveNote(t.id, noteText);
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter") (e.target as HTMLInputElement).blur();
              if (e.key === "Escape") {
                e.stopPropagation();
                e.currentTarget.dataset.cancelled = "1";
                setEditing(null);
              }
            }} />
        )}
      </td>
    );
  };

  const categoryView = (t: Transaction) => {
    if (t.transfer_id) return <span className="xfer">⇄ Transfer</span>;
    if (t.splits?.length) {
      const sum = splitSummary(t.splits as Part[], (id) => labels.categoryName.get(id) ?? "?");
      return <span className="split-cell" title={sum.title}>{sum.text}</span>;
    }
    return t.category_id ? labels.categoryName.get(t.category_id) ?? "?" : <span className="uncat">Uncategorized</span>;
  };

  const filtersOn = ["q", "account_id", "label_state", "category_id", "uncategorized", "payee_id", "tag_id",
    "amount_min", "amount_max", "normalized_key", "recurring_series_id", "transfer", "category_group_id", "start", "end", "status", "kind", "no_payee",
    "group_id", "moved_to_account_id", "moved"].filter((k) => params.get(k)).length;

  return (
    <>
      {error && <ErrorBox message={error} />}
      {splitting && (
        <SplitDialog key={splitting.id} txn={splitting} onClose={() => setSplitting(null)}
          onSaved={(before, action) => {
            const t = splitting;
            setSplitting(null);
            const labels: Snapshot[] = before ? [] : [{
              id: t.id, payee_id: t.payee_id ?? null, category_id: t.category_id ?? null,
              label_state: t.label_state, rule_id: t.rule_id ?? null, tag_ids: t.tag_ids ?? [],
            }];
            setUndo({ before: labels, text: action === "split" ? "Split saved" : "Unsplit", split: { id: t.id, parts: before } });
            notifyLabelsChanged();
            void load();
          }} />
      )}
      {undo && (
        <UndoBar busy={busy} onUndo={() => void doUndo()} onDismiss={() => setUndo(null)}>{undo.text}</UndoBar>
      )}
      <section className="panel">
        {FROM[get("from")] && (
          <div className="from-bar">
            <Link to={FROM[get("from")].to}>← back to {FROM[get("from")].label}</Link>
            <span className="mono muted">showing the rows behind the figure you clicked</span>
          </div>
        )}
        <div className="filter-bar">
          <input ref={searchRef} className="search" value={search} placeholder="Search description, payee, note  /"
            onChange={(e) => setSearch(e.target.value)} />
          <select value={get("account_id")} onChange={(e) => set({ account_id: e.target.value, group_id: null, moved_to_account_id: null, moved: null })}>
            <option value="">All accounts</option>
            {accounts.filter((a) => a.kind !== "external").map((a) => (
              <option key={a.id} value={a.id}>{accountOption(a)}</option>
            ))}
          </select>
          <select value={get("label_state")} onChange={(e) => set({ label_state: e.target.value })}>
            <option value="">Any state</option>
            {(Object.keys(LABEL_STATE) as LabelState[]).map((s) => (
              <option key={s} value={s}>{LABEL_STATE[s].glyph} {LABEL_STATE[s].text}</option>
            ))}
          </select>
          <div className="filter-picker">
            <CategoryPicker value={num("category_id")} onChange={(v) => set({ category_id: v, uncategorized: null })} />
          </div>
          <button className={`chip ${get("uncategorized") === "1" ? "active" : ""}`}
            onClick={() => set({ uncategorized: get("uncategorized") === "1" ? null : 1, category_id: null })}>
            Uncategorized
          </button>
          <div className="filter-picker">
            <PayeePicker value={num("payee_id")} onChange={(v) => set({ payee_id: v })} />
          </div>
          <div className="filter-picker">
            <Combobox options={labels.tagOptions} placeholder="#tag…" value={num("tag_id")}
              onChange={(v) => set({ tag_id: v })} />
          </div>
          <select value={get("transfer")} onChange={(e) => set({ transfer: e.target.value })}
            disabled={!!get("group_id")}
            title={get("group_id") ? "The group decides: money moved in or out counts, transfers inside it don't" : undefined}>
            <option value="">Transfers: shown</option>
            <option value="0">Transfers: hidden</option>
            <option value="1">Transfers only</option>
          </select>
          {amountFilter("amount_min")}
          {amountFilter("amount_max")}
          {(get("start") || get("end")) && (
            <span className="tag-chip mono">
              date {get("start") || "…"} → {get("end") || "…"}
              <button onClick={() => set({ start: null, end: null })} aria-label="Remove">×</button>
            </span>
          )}
          {get("category_group_id") && (
            <span className="tag-chip">
              group = {labels.groups.find((g) => g.id === num("category_group_id"))?.name ?? get("category_group_id")}
              <button onClick={() => set({ category_group_id: null })} aria-label="Remove">×</button>
            </span>
          )}
          {get("kind") && (
            <span className="tag-chip mono">
              {get("kind")} only
              <button onClick={() => set({ kind: null })} aria-label="Remove">×</button>
            </span>
          )}
          {get("no_payee") === "1" && (
            <span className="tag-chip mono">
              no payee
              <button onClick={() => set({ no_payee: null })} aria-label="Remove">×</button>
            </span>
          )}
          {get("status") && (
            <span className="tag-chip mono">
              {get("status")} only
              <button onClick={() => set({ status: null })} aria-label="Remove">×</button>
            </span>
          )}
          {get("group_id") && (
            <span className="tag-chip mono" title="Rows counted in this account group, money moved in and out included">
              group = {groups.find((g) => String(g.id) === get("group_id"))?.name ?? `#${get("group_id")}`}
              {get("moved_to_account_id") && <> · moved ⇄ {acctById.get(Number(get("moved_to_account_id")))?.name ?? get("moved_to_account_id")}</>}
              {get("moved") === "1" && <> · money moved in or out</>}
              <button onClick={() => set({ group_id: null, moved_to_account_id: null, moved: null, transfer: get("from") ? "0" : null })}
                aria-label="Remove">×</button>
            </span>
          )}
          {get("recurring_series_id") && (
            <span className="tag-chip mono">
              recurring series #{get("recurring_series_id")}
              <button onClick={() => set({ recurring_series_id: null })} aria-label="Remove">×</button>
            </span>
          )}
          {get("normalized_key") && (
            <span className="tag-chip mono">
              merchant = {get("normalized_key")}
              <button onClick={() => set({ normalized_key: null })} aria-label="Remove">×</button>
            </span>
          )}
          {filtersOn > 0 && (
            <button className="chip" onClick={() => {
              setSearch("");
              set({ q: null, account_id: null, label_state: null, category_id: null, uncategorized: null,
                payee_id: null, tag_id: null, amount_min: null, amount_max: null, normalized_key: null, recurring_series_id: null, transfer: null,
                category_group_id: null, start: null, end: null, status: null, from: null, kind: null, no_payee: null,
                group_id: null, moved_to_account_id: null, moved: null });
            }}>Clear filters</button>
          )}
          <span className="mono muted count">
            {totals ? `${totals.count.toLocaleString()} rows` : ""}
          </span>
        </div>

        {selected.size > 0 && (
          <div className="bulk-bar">
            <span className="mono">
              {offPage > 0
                ? <><b>{selected.size.toLocaleString()}</b> selected ({offPage.toLocaleString()} on other pages) · Esc clears</>
                : <><b>{selected.size}</b> selected · {formatCents(selectedSum)}</>}
            </span>
            <label>Payee <span className="kbd">P</span>
              <PayeePicker inputRef={bulkPayee} value={null} onError={setError}
                onChange={(v) => void apply([...selected], { payee_id: v }, `Set payee on ${selected.size}`)} />
            </label>
            <label>Category <span className="kbd">C</span>
              <CategoryPicker inputRef={bulkCategory} value={null} onError={setError}
                onChange={(v) => void apply([...selected], { category_id: v }, `Set category on ${selected.size}`)} />
            </label>
            <label>Add tag <span className="kbd">T</span>
              <TagPicker inputRef={bulkTag} value={[]} onError={setError}
                onChange={(v) => void apply([...selected], { add_tag_ids: v }, `Tagged ${selected.size}`)} />
            </label>
            <button disabled={busy} onClick={() => void apply([...selected], { state: "reviewed" }, `Marked ${selected.size} reviewed`)}>
              Mark reviewed <span className="kbd">E</span>
            </button>
            <button disabled={busy} title="Hand the rows back to the rules"
              onClick={() => void apply([...selected], { state: "unprocessed" }, `Reset ${selected.size} to rules`)}>
              Reset to rules
            </button>
            <button onClick={() => setSelected(new Set())}>Clear <span className="kbd">esc</span></button>
          </div>
        )}

        <div className="scroll data-grid" style={{ maxHeight: "calc(100vh - 360px)" }}>
          <table className="grid">
            <thead>
              <tr>
                <th style={{ width: 28 }}>
                  <input type="checkbox" aria-label="Select all"
                    checked={rows.length > 0 && selected.size === rows.length}
                    onChange={(e) => setSelected(e.target.checked ? new Set(rows.map((r) => r.id)) : new Set())} />
                </th>
                {th("date", "Date")}
                <th>Acct</th>
                {th("description", "Description")}
                {th("payee", "Payee")}
                <th>Category</th>
                <th>Tags</th>
                <th>Note</th>
                {th("amount", "USD", "num")}
                <th>Label</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((t, i) => {
                const st = LABEL_STATE[t.label_state];
                return (
                  <tr key={t.id}
                    className={[t.status === "pending" ? "pending" : "", selected.has(t.id) ? "selected" : "",
                      i === focus ? "focused" : ""].join(" ")}
                    onClick={(e) => clickRow(i, e)}>
                    <td onClick={(e) => e.stopPropagation()}>
                      <input type="checkbox" checked={selected.has(t.id)} onChange={() => {
                        toggle(t.id);
                        setAnchor(i);
                      }} />
                    </td>
                    <td className="mono">{t.posted_date}</td>
                    <td className="acct-cell" title={accountTitle(acctById.get(t.account_id))}>{accountLabel(acctById.get(t.account_id))}</td>
                    <td className="mono desc" title={`${t.raw_description}\nmerchant: ${t.normalized_key}`}>{t.raw_description}</td>
                    {cell(t, "payee", t.payee_id ? labels.payeeName.get(t.payee_id) : <span className="muted">—</span>)}
                    {cell(t, "category", categoryView(t))}
                    {cell(t, "tags", (t.tag_ids ?? []).map((id) => <span key={id} className="tag">#{labels.tagName.get(id) ?? id}</span>))}
                    {cell(t, "note", <span className="note-text">{t.note}</span>)}
                    <td className={`num mono ${t.status === "pending" ? "muted" : t.transfer_id ? "xfer" : signClass(t.amount_cents)}`}>
                      {t.transfer_id ? formatTransfer(t.amount_cents) : formatCents(t.amount_cents)}
                    </td>
                    <td>
                      {t.status === "pending" ? <span className="badge pending">◌ Pending</span>
                        : <span className={`badge ${st.badge}`}>{st.glyph} {t.label_state === "auto" && t.rule_id ? `Rule · R${t.rule_id}` : st.text}</span>}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {rows.length === 0 && <div className="empty">No transactions match these filters.</div>}
        </div>

        {totals && (
          <div className="panel-foot mono grid-foot">
            <span>
              {totals.count.toLocaleString()} rows
              {totals.pending_count ? ` · ${totals.pending_count} pending (${formatCents(totals.pending_cents ?? 0)}) not counted` : ""}
            </span>
            <span>Income <span className="pos">{formatCents(totals.income_cents)}</span></span>
            <span>Spending <span className="neg">{formatCents(totals.spending_cents)}</span></span>
            <span className="xfer" title="Money moved out; each transfer counted once">
              Transfers {formatTransfer(totals.transfers_cents)} excl.{totals.transfers_count ? ` · ${totals.transfers_count} rows` : ""}
            </span>
            <span>Net <span className={signClass(totals.net_cents)}>{formatCents(totals.net_cents)}</span></span>
            <span className="chips">
              <span className="muted">{totals.count ? offset + 1 : 0}–{Math.min(offset + PAGE, totals.count)}</span>
              <button disabled={offset === 0} onClick={() => set({ offset: Math.max(0, offset - PAGE) || null })}>Prev</button>
              <button disabled={offset + PAGE >= totals.count} onClick={() => set({ offset: offset + PAGE })}>Next</button>
            </span>
          </div>
        )}
        <div className="key-hints mono muted">
          ↑↓ J K row · ⇧↑↓ extend · x select · Ctrl A all matching · ⇧-click a header: 2nd sort · P C T edit · N note · E reviewed · S split · double-click a cell to edit · esc · ⌘Z undo
        </div>
      </section>
    </>
  );
}
