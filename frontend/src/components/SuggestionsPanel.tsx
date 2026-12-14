import { useCallback, useEffect, useState } from "react";
import { api, errorText, type Account, type BankCategory, type RuleSuggestion } from "../api/client";
import Dialog from "./Dialog";
import ErrorBox from "./ErrorBox";
import { CategoryPicker } from "./LabelPickers";
import RuleEditor from "./RuleEditor";
import UndoBar from "./UndoBar";
import { useLabelData } from "../lib/labelStore";
import { formatCents, signClass } from "../lib/money";
import { fromField, notifyLabelsChanged } from "../lib/review";
import {
  SOURCE_LABEL, acceptSuggestion, acceptedText, draftFromSuggestion, matchText, setsText, undoAccepted,
  type Accepted,
} from "../lib/suggestions";

const keyOf = (s: RuleSuggestion) => `${s.match_op}:${s.match_value}`;

/**
 * Rules › Suggestions (FEAT-0010): proposed rules ranked by the rows they would label.
 * Accept creates and applies the rule (Undo removes it), Edit opens the rule editor
 * prefilled, Dismiss hides it for good. Below, Chase's own card categories can be mapped
 * once to yours, which gives more suggestions a category.
 */
export default function SuggestionsPanel({ suggestions, accounts, onChanged }: {
  suggestions: RuleSuggestion[] | null;
  accounts: Account[];
  onChanged: () => Promise<void>;
}) {
  const labels = useLabelData();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [undo, setUndo] = useState<{ accepted: Accepted; text: string } | null>(null);
  const [editing, setEditing] = useState<RuleSuggestion | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [bank, setBank] = useState<BankCategory[]>([]);

  const loadBank = useCallback(async () => {
    const { data } = await api.GET("/api/bank-categories");
    if (data) setBank(data);
  }, []);
  useEffect(() => void loadBank(), [loadBank]);

  // ⌘/Ctrl+Z undoes the last accept, as the Undo bar says (not while typing).
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (!undo || fromField(e) || !(e.metaKey || e.ctrlKey) || e.key.toLowerCase() !== "z") return;
      e.preventDefault();
      void doUndo();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  const sets = (s: RuleSuggestion) =>
    setsText(s, (id) => labels.payeeName.get(id), (id) => labels.categoryName.get(id));

  async function run(fn: () => Promise<{ error?: unknown }>) {
    setBusy(true);
    const { error: err } = await fn();
    setBusy(false);
    if (err) {
      setError(errorText(err));
      return false;
    }
    setError(null);
    return true;
  }

  async function accept(s: RuleSuggestion) {
    let accepted: Accepted | undefined;
    const ok = await run(async () => {
      const res = await acceptSuggestion(s);
      accepted = res.data;
      return res;
    });
    if (!ok || !accepted) return;
    setUndo({ accepted, text: acceptedText(s, accepted) });
    notifyLabelsChanged();
    await onChanged();
  }

  async function doUndo() {
    if (!undo) return;
    const u = undo;
    if (await run(() => undoAccepted(u.accepted))) {
      setUndo(null);
      notifyLabelsChanged();
      await onChanged();
    }
  }

  async function dismiss(s: RuleSuggestion) {
    const body = { match_field: s.match_field, match_op: s.match_op, match_value: s.match_value };
    if (await run(() => api.POST("/api/rules/suggestions/dismiss", { body }))) await onChanged();
  }

  async function restoreDismissed() {
    if (await run(() => api.DELETE("/api/rules/suggestions/dismissed"))) await onChanged();
  }

  async function mapBank(b: BankCategory, mapped: boolean, category_id: number | null) {
    const body = { bank_category: b.bank_category, mapped, category_id };
    if (await run(() => api.PUT("/api/bank-categories", { body }))) {
      await loadBank();
      await onChanged();
    }
  }

  const list = suggestions ?? [];
  const unmapped = bank.filter((b) => !b.mapped).length;
  return (
    <>
      {error && <ErrorBox message={error} />}
      {undo && (
        <UndoBar busy={busy} onUndo={() => void doUndo()} onDismiss={() => setUndo(null)}>{undo.text}</UndoBar>
      )}
      <section className="panel">
        <div className="panel-head">
          <span className="panel-title">Suggested rules · {list.length}</span>
          <span className="chips">
            <span className="mono muted">ranked by unprocessed rows · reviewed rows are never changed</span>
            <button className="chip" disabled={busy} title="Show suggestions you dismissed again"
              onClick={() => void restoreDismissed()}>
              Restore dismissed
            </button>
          </span>
        </div>
        <table className="grid">
          <thead>
            <tr><th>When</th><th>Sets</th><th className="num">Rows</th><th className="num">USD</th><th>Why</th><th /></tr>
          </thead>
          <tbody>
            {list.map((s) => (
              <SuggestionRow key={keyOf(s)} s={s} sets={sets(s)} busy={busy} open={open === keyOf(s)}
                onToggle={() => setOpen(open === keyOf(s) ? null : keyOf(s))}
                onAccept={() => void accept(s)} onEdit={() => setEditing(s)} onDismiss={() => void dismiss(s)} />
            ))}
          </tbody>
        </table>
        {suggestions === null && <div className="empty">Loading…</div>}
        {suggestions !== null && list.length === 0 && (
          <div className="empty">
            No suggestions right now. They come from rows you label by hand, merchants sharing a
            name, Chase's card categories and a list of common merchants.
          </div>
        )}
        <div className="panel-foot mono">
          <span>Accept creates the rule after your others and applies it now</span>
          <span>{list.reduce((n, s) => n + s.count, 0).toLocaleString()} rows in all (a row can be in two)</span>
        </div>
      </section>

      <section className="panel">
        <div className="panel-head">
          <span className="panel-title">Chase card categories{unmapped ? ` · ${unmapped} not mapped` : ""}</span>
          <span className="mono muted">map each once; suggestions then use it for merchants Chase files under it</span>
        </div>
        <table className="grid">
          <thead><tr><th>Chase category</th><th className="num">Rows</th><th>Your category</th><th /></tr></thead>
          <tbody>
            {bank.map((b) => (
              <tr key={b.bank_category}>
                <td>{b.bank_category}</td>
                <td className="num mono">{b.rows}</td>
                <td style={{ minWidth: 260 }}>
                  {b.mapped && b.category_id === null ? (
                    <span className="muted">Ignored</span>
                  ) : (
                    <CategoryPicker value={b.category_id ?? null} disabled={busy} onError={setError}
                      onChange={(id) => void mapBank(b, id !== null, id)} />
                  )}
                </td>
                <td className="num">
                  {b.mapped && b.category_id === null ? (
                    <button className="chip" disabled={busy} onClick={() => void mapBank(b, false, null)}>Undo ignore</button>
                  ) : (
                    <button className="chip" disabled={busy} title="Chase's category says nothing about your categories"
                      onClick={() => void mapBank(b, true, null)}>Ignore</button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {bank.length === 0 && <div className="empty">No imported rows carry a Chase category yet (card exports do).</div>}
      </section>

      {editing && (
        <Dialog title="Edit suggested rule" wide onClose={() => setEditing(null)}>
          <RuleEditor
            initial={draftFromSuggestion(editing, editing.payee_id != null ? labels.payeeName.get(editing.payee_id) : undefined)}
            accounts={accounts}
            onCancel={() => setEditing(null)}
            onSaved={() => {
              setEditing(null);
              notifyLabelsChanged();
              void onChanged();
            }}
          />
        </Dialog>
      )}
    </>
  );
}

function SuggestionRow({ s, sets, busy, open, onToggle, onAccept, onEdit, onDismiss }: {
  s: RuleSuggestion;
  sets: string;
  busy: boolean;
  open: boolean;
  onToggle: () => void;
  onAccept: () => void;
  onEdit: () => void;
  onDismiss: () => void;
}) {
  return (
    <>
      <tr className="selectable" onClick={onToggle}>
        <td className="wrap">
          <span className="mono">{matchText(s)}</span>
          {s.keys.length > 1 && <span className="muted small"> · {s.keys.length} merchant keys {open ? "▾" : "▸"}</span>}
        </td>
        <td className="wrap">→ {sets || <span className="muted">nothing</span>}</td>
        <td className="num mono">{s.count}</td>
        <td className={`num mono ${signClass(s.sum_cents)}`}>{formatCents(s.sum_cents)}</td>
        <td className="wrap">
          <span className="badge neutral">{SOURCE_LABEL[s.source]}</span>{" "}
          <span className="muted small">{s.reason}</span>
          {s.reviewed_different > 0 && (
            <span className="badge warning" title="Reviewed rows it matches that you labelled otherwise; they keep their labels">
              {" "}{s.reviewed_different} reviewed differ
            </span>
          )}
        </td>
        <td className="num" style={{ whiteSpace: "nowrap" }} onClick={(e) => e.stopPropagation()}>
          <button className="primary" disabled={busy} onClick={onAccept}>Accept</button>{" "}
          <button disabled={busy} onClick={onEdit}>Edit</button>{" "}
          <button className="chip" disabled={busy} title="Never suggest this again" onClick={onDismiss}>Dismiss</button>
        </td>
      </tr>
      {open && (
        <tr>
          <td colSpan={6} className="mono muted small wrap">{s.keys.join(" · ")}</td>
        </tr>
      )}
    </>
  );
}
