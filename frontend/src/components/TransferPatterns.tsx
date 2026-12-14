import { useCallback, useEffect, useState } from "react";
import { api, errorText, type Account, type Rule } from "../api/client";
import { accountLabel } from "../lib/accounts";
import { useLabelData } from "../lib/labelStore";
import { formatTransfer } from "../lib/money";
import { notifyLabelsChanged } from "../lib/review";
import { draftFromRule, transferDraft, type RuleDraft } from "../lib/rules";
import type { components } from "../api/schema";
import Dialog from "./Dialog";
import ErrorBox from "./ErrorBox";
import RuleEditor from "./RuleEditor";

type Pattern = components["schemas"]["TransferPatternOut"];

/**
 * Review › Transfers: repeating transfers by accounts and amount (FEAT-0023). "Label…"
 * makes a transfer rule for one (both sides of every such transfer, paired or not), e.g.
 * Checking → Pat - Checking $100 → Allowance. The rest stay unlabelled.
 */
export default function TransferPatterns({ accounts, onChanged }: {
  accounts: Account[];
  onChanged: () => Promise<void>;
}) {
  const labels = useLabelData();
  const [patterns, setPatterns] = useState<Pattern[] | null>(null);
  const [rules, setRules] = useState<Map<number, Rule>>(new Map());
  const [editing, setEditing] = useState<{ draft: RuleDraft; ruleId?: number } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [all, setAll] = useState(false);

  const load = useCallback(async () => {
    const [p, r] = await Promise.all([api.GET("/api/transfers/patterns"), api.GET("/api/rules")]);
    if (p.data) setPatterns(p.data);
    if (r.data) setRules(new Map(r.data.map((x) => [x.id, x])));
    const err = p.error ?? r.error;
    setError(err ? errorText(err) : null);
  }, []);
  useEffect(() => void load(), [load]);

  const name = (id: number | null | undefined) => (id == null ? "?" : accountLabel(accounts.find((a) => a.id === id)));
  const ruleLabel = (r: Rule) =>
    [r.set_payee_id && labels.payeeName.get(r.set_payee_id), r.set_category_id && labels.categoryName.get(r.set_category_id),
      ...(r.add_tag_ids ?? []).map((t) => `#${labels.tagName.get(t) ?? t}`)].filter(Boolean).join(" · ");

  const list = patterns ?? [];
  const shown = all ? list : list.slice(0, 8);
  const labelled = list.filter((p) => p.rule_id != null).length;
  return (
    <section className="panel">
      <div className="panel-head">
        <span className="panel-title">Repeating transfers{list.length ? ` · ${labelled} of ${list.length} labeled` : ""}</span>
        <span className="mono muted">label the ones that mean something, like an allowance · both sides get the label</span>
      </div>
      {error && <ErrorBox message={error} />}
      <table className="grid">
        <thead>
          <tr><th>From</th><th>To</th><th className="num">Amount</th><th className="num">Times</th><th>Last</th><th>Label</th><th /></tr>
        </thead>
        <tbody>
          {shown.map((p) => {
            const rule = p.rule_id != null ? rules.get(p.rule_id) : undefined;
            return (
              <tr key={`${p.from_account_id}-${p.to_account_id}-${p.amount_cents}`}>
                <td>{name(p.from_account_id)}</td>
                <td>{name(p.to_account_id)}</td>
                <td className="num mono xfer">{formatTransfer(p.amount_cents)}</td>
                <td className="num mono">{p.count}</td>
                <td className="mono muted">{p.last_date}</td>
                <td>{rule ? ruleLabel(rule) || rule.name : <span className="muted">—</span>}</td>
                <td className="num">
                  {rule ? (
                    <button className="chip" onClick={() => setEditing({ draft: draftFromRule(rule), ruleId: rule.id })}>Edit rule</button>
                  ) : (
                    <button onClick={() => setEditing({ draft: transferDraft(p, name) })}>Label…</button>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {patterns !== null && list.length === 0 && <div className="empty">No transfer repeats yet.</div>}
      {list.length > 8 && (
        <div className="panel-foot mono">
          <span>{all ? list.length : 8} of {list.length} shown</span>
          <button className="chip" onClick={() => setAll(!all)}>{all ? "Show fewer" : "Show all"}</button>
        </div>
      )}
      {editing && (
        <Dialog title={editing.ruleId ? "Edit transfer rule" : "Label these transfers"} wide onClose={() => setEditing(null)}>
          <RuleEditor
            initial={editing.draft}
            ruleId={editing.ruleId}
            accounts={accounts}
            onCancel={() => setEditing(null)}
            onSaved={() => {
              setEditing(null);
              notifyLabelsChanged();
              void load();
              void onChanged();
            }}
          />
        </Dialog>
      )}
    </section>
  );
}
