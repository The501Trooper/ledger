import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api, errorText, type Account, type Rule, type RuleSuggestion } from "../api/client";
import Dialog from "../components/Dialog";
import ErrorBox from "../components/ErrorBox";
import Page from "../components/Page";
import RuleEditor from "../components/RuleEditor";
import SuggestionsPanel from "../components/SuggestionsPanel";
import { accountLabel } from "../lib/accounts";
import { useLabelData } from "../lib/labelStore";
import { formatCents } from "../lib/money";
import { fromField, notifyLabelsChanged } from "../lib/review";
import { describeRule, draftFromRule, emptyDraft, moveId } from "../lib/rules";

/**
 * Rules (DESIGN.md §8): ordered list, first match wins. Editor in the right pane with a live
 * impact preview. Reorder by dragging a row, with ↑/↓, or ⌥↑↓ on the selected rule; a toast
 * says how many transactions changed label, with Undo (FEAT-0013).
 */
export default function RulesPage() {
  const labels = useLabelData();
  const [rules, setRules] = useState<Rule[]>([]);
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [selected, setSelected] = useState<number | "new" | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<Rule | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [undoOrder, setUndoOrder] = useState<number[] | null>(null);
  const [dragId, setDragId] = useState<number | null>(null);
  const [overId, setOverId] = useState<number | null>(null);
  const [params, setParams] = useSearchParams();
  const view = params.get("view") === "suggestions" ? "suggestions" : "rules";
  const [suggestions, setSuggestions] = useState<RuleSuggestion[] | null>(null);

  const loadSuggestions = useCallback(async () => {
    const { data } = await api.GET("/api/rules/suggestions");
    if (data) setSuggestions(data);
  }, []);
  const load = useCallback(async () => {
    const { data, error } = await api.GET("/api/rules");
    if (error) setError(errorText(error));
    else setRules(data);
    void loadSuggestions(); // rules and labels change what is worth suggesting
  }, [loadSuggestions]);
  useEffect(() => {
    void load();
    void api.GET("/api/accounts").then(({ data }) => data && setAccounts(data));
  }, [load]);

  const act = useCallback(async (fn: () => Promise<{ error?: unknown }>, after?: string) => {
    setBusy(true);
    setUndoOrder(null); // a reorder's Undo never outlives other changes
    const { error } = await fn();
    setBusy(false);
    if (error) return setError(errorText(error));
    setError(null);
    if (after) setNotice(after);
    notifyLabelsChanged();
    await load();
  }, [load]);

  // PUT the new order; the API reports how many transactions changed label.
  const reorder = useCallback(async (ids: number[], text: string, undoable = true) => {
    const before = rules.map((r) => r.id);
    setBusy(true);
    const { data, error } = await api.PUT("/api/rules/order", { body: { ids } });
    setBusy(false);
    if (error || !data) return setError(errorText(error));
    setError(null);
    setRules(data.rules);
    // `changed` counts rows whose winning rule changed, even if the label is the same.
    setNotice(`${text} · ${data.changed} transaction${data.changed === 1 ? "" : "s"} re-matched`);
    setUndoOrder(undoable ? before : null);
    notifyLabelsChanged();
  }, [rules]);

  const move = useCallback((rule: Rule, delta: number) => {
    const ids = rules.map((r) => r.id);
    const i = ids.indexOf(rule.id);
    const j = i + delta;
    if (j < 0 || j >= ids.length) return;
    [ids[i], ids[j]] = [ids[j], ids[i]];
    const other = rules[j];
    void reorder(ids, `R${rule.id} moved ${delta < 0 ? "above" : "below"} R${other.id}`);
  }, [reorder, rules]);

  const drop = (target: Rule) => {
    const id = dragId;
    setDragId(null);
    setOverId(null);
    if (id === null || id === target.id) return;
    const ids = rules.map((r) => r.id);
    const up = ids.indexOf(id) > ids.indexOf(target.id);
    void reorder(moveId(ids, id, target.id), `R${id} moved ${up ? "above" : "below"} R${target.id}`);
  };

  const current = typeof selected === "number" ? rules.find((r) => r.id === selected) : undefined;

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (fromField(e) || !current || !e.altKey) return;
      if (e.key === "ArrowUp") move(current, -1);
      else if (e.key === "ArrowDown") move(current, 1);
      else return;
      e.preventDefault();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [current, move]);

  const sets = (r: Rule) => [
    r.set_payee_id ? labels.payeeName.get(r.set_payee_id) : null,
    r.set_category_id ? labels.categoryName.get(r.set_category_id) : null,
    ...(r.add_tag_ids ?? []).map((t) => `#${labels.tagName.get(t) ?? t}`),
  ].filter(Boolean).join(" · ");

  const conditions = (r: Rule) => [
    r.account_id ? accountLabel(accounts.find((a) => a.id === r.account_id)) : null,
    r.bank_type ? r.bank_type : null,
    r.amount_min_cents != null || r.amount_max_cents != null
      ? `${r.amount_min_cents != null ? formatCents(r.amount_min_cents) : "…"} to ${r.amount_max_cents != null ? formatCents(r.amount_max_cents) : "…"}`
      : null,
  ].filter((x): x is string => !!x);

  return (
    <Page
      title="Rules"
      context={`${rules.length} rules · first match wins · rules never change ● reviewed rows`}
      actions={
        <>
          <button disabled={busy} onClick={() => void act(async () => {
            const res = await api.POST("/api/rules/apply");
            if (res.data) setNotice(`Re-applied rules · ${res.data.changed} rows changed`);
            return res;
          })}>Apply all rules</button>
          <button className="primary" onClick={() => setSelected("new")}>New rule</button>
        </>
      }
    >
      <div className="chips" style={{ marginBottom: 12 }}>
        <button className={`chip ${view === "rules" ? "active" : ""}`} onClick={() => setParams({})}>Rules · {rules.length}</button>
        <button className={`chip ${view === "suggestions" ? "active" : ""}`} onClick={() => setParams({ view: "suggestions" })}>
          Suggestions{suggestions ? ` · ${suggestions.length}` : ""}
        </button>
      </div>
      {view === "suggestions" ? (
        <SuggestionsPanel suggestions={suggestions} accounts={accounts} onChanged={load} />
      ) : (<>
      {error && <ErrorBox message={error} />}
      {notice && (
        <div className="callout">
          <span>{notice}</span>
          <span className="chips">
            {undoOrder && (
              <button disabled={busy} onClick={() => {
                const prev = undoOrder;
                setUndoOrder(null);
                void reorder(prev, "Order restored", false);
              }}>Undo</button>
            )}
            <button className="chip" onClick={() => { setNotice(null); setUndoOrder(null); }}>×</button>
          </span>
        </div>
      )}
      <div className="rules-split">
        <section className="panel">
          <div className="panel-head">
            <span className="panel-title">Order</span>
            <span className="mono muted">drag ⋮⋮ or ⌥↑↓ to move</span>
          </div>
          <table className="grid">
            <thead>
              <tr><th>#</th><th>When</th><th>Sets</th><th className="num">Matches</th><th>Last</th><th>On</th></tr>
            </thead>
            <tbody>
              {rules.map((r, i) => (
                <tr key={r.id}
                  className={`selectable ${selected === r.id ? "selected" : ""} ${r.enabled ? "" : "disabled-row"} ${overId === r.id && dragId !== null && dragId !== r.id ? (rules.findIndex((x) => x.id === dragId) < i ? "drop-target below" : "drop-target") : ""}`}
                  onClick={() => setSelected(r.id)}
                  draggable={!busy}
                  onDragStart={(e) => {
                    setDragId(r.id);
                    e.dataTransfer.effectAllowed = "move";
                    e.dataTransfer.setData("text/plain", String(r.id)); // Firefox needs data
                  }}
                  onDragOver={(e) => { if (dragId !== null) { e.preventDefault(); setOverId(r.id); } }}
                  onDragLeave={() => setOverId((o) => (o === r.id ? null : o))}
                  onDrop={(e) => { e.preventDefault(); drop(r); }}
                  onDragEnd={() => { setDragId(null); setOverId(null); }}>
                  <td className="mono" style={{ whiteSpace: "nowrap" }}>
                    <span className="muted drag-handle" aria-hidden>⋮⋮</span> {r.priority}{" "}
                    <button className="chip" disabled={busy || i === 0} onClick={(e) => { e.stopPropagation(); move(r, -1); }} aria-label="Move up">↑</button>
                    <button className="chip" disabled={busy || i === rules.length - 1} onClick={(e) => { e.stopPropagation(); move(r, 1); }} aria-label="Move down">↓</button>
                  </td>
                  <td className="wrap">
                    <div>{r.name}</div>
                    <div className="mono muted small">
                      {describeRule(r, (id) => accountLabel(accounts.find((a) => a.id === id)))}
                      {conditions(r).map((c) => <span key={c} className="tag">{c}</span>)}
                    </div>
                  </td>
                  <td className="wrap">→ {sets(r) || <span className="muted">nothing</span>}</td>
                  <td className="num mono">{r.match_count ?? 0}</td>
                  <td className="mono muted">{r.last_matched ?? ""}</td>
                  <td onClick={(e) => e.stopPropagation()}>
                    <input type="checkbox" checked={r.enabled} aria-label="Enabled" disabled={busy}
                      onChange={(e) => void act(() => api.PATCH("/api/rules/{rule_id}", {
                        params: { path: { rule_id: r.id } }, body: { enabled: e.target.checked },
                      }))} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {rules.length === 0 && <div className="empty">No rules yet. Label a group and save it as a rule.</div>}
          <div className="panel-foot mono">
            <span>{rules.length} rules · {rules.filter((r) => r.enabled).length} enabled</span>
            <span>{rules.reduce((n, r) => n + (r.match_count ?? 0), 0).toLocaleString()} rows labeled by rules</span>
          </div>
        </section>

        <section className="panel">
          <div className="panel-head">
            <span className="panel-title">
              {selected === "new" ? "New rule" : current ? `Edit R${current.id} · priority ${current.priority}` : "Editor"}
            </span>
            {current && <button className="danger" disabled={busy} onClick={() => setConfirmDelete(current)}>Delete</button>}
          </div>
          {selected === "new" ? (
            <RuleEditor key="new" initial={emptyDraft()} accounts={accounts}
              onCancel={() => setSelected(null)}
              onSaved={(r) => {
                setSelected(r.id);
                setUndoOrder(null);
                void load();
              }} />
          ) : current ? (
            <RuleEditor key={current.id} ruleId={current.id} priority={current.priority} initial={draftFromRule(current)}
              accounts={accounts} onSaved={() => { setUndoOrder(null); void load(); }} />
          ) : (
            <div className="empty">Select a rule to edit it, or create a new one.</div>
          )}
        </section>
      </div>
      </>)}

      {confirmDelete && (
        <Dialog title={`Delete rule R${confirmDelete.id} "${confirmDelete.name}"?`} onClose={() => setConfirmDelete(null)}>
          <div className="detail-body">
            {confirmDelete.match_count ?? 0} transactions it labeled go back to the next matching rule, or to
            unprocessed. Reviewed transactions keep their labels.
          </div>
          <div className="actions-row">
            <button onClick={() => setConfirmDelete(null)}>Cancel <span className="kbd">esc</span></button>
            <button className="destructive" disabled={busy} onClick={() => {
              const r = confirmDelete;
              setConfirmDelete(null);
              setSelected(null);
              void act(() => api.DELETE("/api/rules/{rule_id}", { params: { path: { rule_id: r.id } } }),
                `Deleted R${r.id}`);
            }}>Delete rule</button>
          </div>
        </Dialog>
      )}
    </Page>
  );
}
