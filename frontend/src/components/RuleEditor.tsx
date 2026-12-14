import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { api, errorText, type Account, type Impact, type Rule } from "../api/client";
import { accountLabel, accountOption, accountTitle } from "../lib/accounts";
import { splitByRanges } from "../lib/fuzzy";
import { useLabelData } from "../lib/labelStore";
import { formatCents, formatTransfer, signClass } from "../lib/money";
import { notifyLabelsChanged } from "../lib/review";
import { describeRule, ruleBody, type MatchField, type MatchOp, type RuleDraft } from "../lib/rules";
import { CategoryPicker, PayeePicker, TagPicker } from "./LabelPickers";

type Bucket = Impact["sample"][number]["bucket"];
const BUCKETS: { value: Bucket | "all"; label: string }[] = [
  { value: "all", label: "All" },
  { value: "new_label", label: "New label" },
  { value: "already_same", label: "Already same" },
  { value: "reviewed_different", label: "Would change" },
  { value: "earlier_rule", label: "Earlier rule wins" },
];

/**
 * Rule form with a live impact panel and preview (DESIGN.md §8 "Save as rule" and Rules
 * editor). Used by the Groups tab dialog and the Rules page. `ruleId` edits a rule.
 */
export default function RuleEditor({
  initial,
  ruleId,
  priority,
  accounts,
  onSaved,
  onCancel,
}: {
  initial: RuleDraft;
  ruleId?: number;
  priority?: number;
  accounts: Account[];
  onSaved: (rule: Rule) => void;
  onCancel?: () => void;
}) {
  const labels = useLabelData();
  const [d, setD] = useState<RuleDraft>(initial);
  const [impact, setImpact] = useState<Impact | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [bucket, setBucket] = useState<Bucket | "all">("all");
  const [overwrite, setOverwrite] = useState(false);
  const [saving, setSaving] = useState(false);
  const seq = useRef(0);

  const set = <K extends keyof RuleDraft>(k: K, v: RuleDraft[K]) => setD((x) => ({ ...x, [k]: v }));
  const built = useMemo(() => ruleBody(d), [d]);
  const bodyKey = JSON.stringify(built);

  // Live preview, debounced; stale responses are dropped.
  useEffect(() => {
    if (!built.ok) {
      setPreviewError(built.error);
      return;
    }
    const n = ++seq.current;
    const t = window.setTimeout(() => {
      void api
        .POST("/api/rules/preview", { body: { ...built.body, rule_id: ruleId ?? null } })
        .then(({ data, error }) => {
          if (n !== seq.current) return;
          setPreviewError(error ? errorText(error) : null);
          setImpact(data ?? null);
        });
    }, 250);
    return () => window.clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- bodyKey captures `built`
  }, [bodyKey, ruleId]);

  const hasAction = d.set_payee_id !== null || d.set_category_id !== null || d.add_tag_ids.length > 0;
  // A disabled rule labels nothing, whatever it matches (BUG-0004).
  const applyCount = impact && d.enabled ? impact.new_label + (overwrite ? impact.reviewed_different : 0) : 0;

  async function save() {
    if (!built.ok || saving) return;
    setSaving(true);
    setSaveError(null);
    const name = d.name.trim() || describeRule(d, acctName).slice(0, 100);
    const res = ruleId
      ? await api.PATCH("/api/rules/{rule_id}", {
          params: { path: { rule_id: ruleId } },
          body: { ...built.body, name, enabled: d.enabled, overwrite_reviewed: overwrite },
        })
      : await api.POST("/api/rules", {
          body: { ...built.body, name, enabled: d.enabled, overwrite_reviewed: overwrite },
        });
    setSaving(false);
    if (res.error || !res.data) return setSaveError(errorText(res.error));
    notifyLabelsChanged();
    onSaved(res.data);
  }

  function onKeyDown(e: KeyboardEvent<HTMLDivElement>) {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
      e.preventDefault();
      e.stopPropagation();
      void save();
    }
  }

  const sample = (impact?.sample ?? []).filter((r) => bucket === "all" || r.bucket === bucket);
  const bucketCount = (b: Bucket | "all") =>
    !impact ? 0
      : b === "all" ? impact.count
        : b === "new_label" ? impact.new_label
          : b === "already_same" ? impact.already_same
            : b === "reviewed_different" ? impact.reviewed_different
              : impact.earlier_rule_wins;
  const acctById = new Map(accounts.map((a) => [a.id, a]));
  const isTransfer = d.transfer_from_account_id !== null || d.transfer_to_account_id !== null;
  const acctName = (id: number) => accountLabel(acctById.get(id));

  return (
    <div className="rule-editor" onKeyDown={onKeyDown}>
      <div className="form-grid">
        <label className="span-2">
          Name
          <input value={d.name} placeholder={describeRule(d, acctName)} onChange={(e) => set("name", e.target.value)} />
        </label>
        <div className="form-row span-2">
          <span className="form-label">When</span>
          <select value={d.match_field} onChange={(e) => set("match_field", e.target.value as MatchField)}>
            <option value="normalized_key">merchant (normalized)</option>
            <option value="raw_description">description (raw)</option>
          </select>
          <select value={d.match_op} onChange={(e) => set("match_op", e.target.value as MatchOp)}>
            <option value="starts_with">starts with</option>
            <option value="contains">contains</option>
            <option value="equals">equals</option>
            <option value="regex">regex</option>
          </select>
          <input className="mono grow" value={d.match_value} placeholder="pattern · case-insensitive"
            onChange={(e) => set("match_value", e.target.value)} />
        </div>
        <div className="form-row span-2">
          <span className="form-label">Only if</span>
          <select value={d.account_id ?? ""} onChange={(e) => set("account_id", e.target.value ? Number(e.target.value) : null)}>
            <option value="">any account</option>
            {accounts.filter((a) => a.kind !== "external").map((a) => (
              <option key={a.id} value={a.id}>{accountOption(a)}</option>
            ))}
          </select>
          <input className="mono" style={{ width: 140 }} value={d.bank_type} placeholder="bank type"
            onChange={(e) => set("bank_type", e.target.value.toUpperCase())} />
          <input className="num" style={{ width: 100 }} value={d.amount_min} placeholder="min −50.00"
            onChange={(e) => set("amount_min", e.target.value)} />
          <span className="muted">to</span>
          <input className="num" style={{ width: 100 }} value={d.amount_max} placeholder="max"
            onChange={(e) => set("amount_max", e.target.value)} />
        </div>
        <div className="form-row span-2">
          <span className="form-label" title="Match only transfers that move money between these accounts (both sides)">Transfer</span>
          <select aria-label="Transfer from" value={d.transfer_from_account_id ?? ""}
            onChange={(e) => set("transfer_from_account_id", e.target.value ? Number(e.target.value) : null)}>
            <option value="">{isTransfer ? "from any account" : "not a transfer rule"}</option>
            {accounts.map((a) => <option key={a.id} value={a.id}>from {accountOption(a)}</option>)}
          </select>
          <select aria-label="Transfer to" value={d.transfer_to_account_id ?? ""}
            onChange={(e) => set("transfer_to_account_id", e.target.value ? Number(e.target.value) : null)}>
            <option value="">{isTransfer ? "to any account" : "—"}</option>
            {accounts.map((a) => <option key={a.id} value={a.id}>to {accountOption(a)}</option>)}
          </select>
          {isTransfer && (
            <span className="muted small">labels both sides · min/max bound the transfer's size (positive)</span>
          )}
        </div>
        <div className="form-row span-2">
          <span className="form-label">Set</span>
          <PayeePicker value={d.set_payee_id} onChange={(v) => set("set_payee_id", v)} onError={setSaveError} />
          <CategoryPicker value={d.set_category_id} onChange={(v) => set("set_category_id", v)} onError={setSaveError} />
          <TagPicker value={d.add_tag_ids} onChange={(v) => set("add_tag_ids", v)} onError={setSaveError} />
        </div>
      </div>

      <div className="impact">
        {previewError ? (
          <div className="error-box"><span className="detail">{previewError}</span></div>
        ) : impact ? (
          <>
            <div className="impact-head">
              <span>
                Affects <b className="mono">{impact.count.toLocaleString()}</b> transactions ·{" "}
                <span className={`mono ${signClass(impact.sum_cents)}`}>{formatCents(impact.sum_cents)}</span>
              </span>
              <span className="chips">
                {BUCKETS.map((b) => (
                  <button key={b.value} className={`chip ${bucket === b.value ? "active" : ""}`}
                    onClick={() => setBucket(b.value)}>
                    {b.label} <span className="mono muted">{bucketCount(b.value)}</span>
                  </button>
                ))}
              </span>
            </div>
            <div className="counters mono">
              <span><b>{impact.new_label}</b> unprocessed → ◐</span>
              <span><b>{impact.already_same}</b> reviewed, same label</span>
              <span className={impact.reviewed_different ? "warn-text" : ""}><b>{impact.reviewed_different}</b> reviewed, different ({overwrite ? "overwritten" : "kept"})</span>
              <span><b>{impact.earlier_rule_wins}</b> earlier rule wins</span>
            </div>
            <div className="scroll" style={{ maxHeight: 260 }}>
              <table className="grid">
                <thead><tr><th>Date</th><th>Acct</th><th>Matched text</th><th>Now</th><th className="num">USD</th></tr></thead>
                <tbody>
                  {sample.map((r) => (
                    <tr key={r.txn.id} className={r.bucket === "reviewed_different" ? "conflict" : ""}>
                      <td className="mono">{r.txn.posted_date}</td>
                      <td className="acct-cell" title={accountTitle(acctById.get(r.txn.account_id))}>{accountLabel(acctById.get(r.txn.account_id))}</td>
                      <td className="mono desc" title={r.txn.raw_description}>
                        {splitByRanges(r.field_text, r.span ? [[r.span[0], r.span[1]]] : []).map((p, i) =>
                          p.bold ? <mark key={i}>{p.text}</mark> : <span key={i}>{p.text}</span>)}
                      </td>
                      <td className="muted">
                        {r.txn.category_id ? labels.categoryName.get(r.txn.category_id) : r.txn.label_state === "unprocessed" ? "○" : "—"}
                      </td>
                      <td className={`num mono ${r.txn.transfer_id ? "xfer" : signClass(r.txn.amount_cents)}`}>
                        {r.txn.transfer_id ? formatTransfer(r.txn.amount_cents) : formatCents(r.txn.amount_cents)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {sample.length === 0 && <div className="empty">No transactions in this bucket.</div>}
            </div>
            {impact.count > impact.sample.length && (
              <div className="muted mono" style={{ padding: "4px 12px" }}>
                showing the newest {impact.sample.length} of {impact.count}
              </div>
            )}
          </>
        ) : (
          <div className="empty">Previewing…</div>
        )}
      </div>

      {saveError && <div className="error-box">{saveError}</div>}
      <div className="actions-row">
        {impact && impact.reviewed_different > 0 && (
          <label className="check">
            <input type="checkbox" checked={overwrite} onChange={(e) => setOverwrite(e.target.checked)} />
            Also overwrite the {impact.reviewed_different} reviewed with different labels (their payee, category and tags are replaced)
          </label>
        )}
        <label className="check">
          <input type="checkbox" checked={d.enabled} onChange={(e) => set("enabled", e.target.checked)} /> Enabled
        </label>
        <span style={{ marginLeft: "auto" }} className="chips">
          {onCancel && <button onClick={onCancel}>Cancel <span className="kbd">esc</span></button>}
          <button className="primary" disabled={saving || !built.ok || !hasAction || !!previewError} onClick={() => void save()}
            title={hasAction ? "" : "Set a payee, category or tag"}>
            Save rule{priority !== undefined ? ` R${priority}` : ""} · apply to {applyCount.toLocaleString()} <span className="kbd">⌘↵</span>
          </button>
        </span>
      </div>
    </div>
  );
}
