import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  api, errorText, type Account, type ReviewGroup, type Snapshot, type Transaction, type TransferSummary,
} from "../../api/client";
import Dialog from "../../components/Dialog";
import EChart, { useChartTheme } from "../../components/EChart";
import ErrorBox from "../../components/ErrorBox";
import { CategoryPicker, PayeePicker, TagPicker } from "../../components/LabelPickers";
import RuleEditor from "../../components/RuleEditor";
import UndoBar from "../../components/UndoBar";
import { accountLabel, accountTitle } from "../../lib/accounts";
import { groupMonthlyOption } from "../../lib/charts";
import { useLabelData } from "../../lib/labelStore";
import { beforeHistoryText, initiallySkipped, knownDoneText, knownGroups } from "../../lib/known";
import { skippedNote } from "../../lib/labels";
import { formatCents, signClass } from "../../lib/money";
import { fromField, monthSpan, notifyLabelsChanged } from "../../lib/review";
import { emptyDraft, type RuleDraft } from "../../lib/rules";
import {
  SOURCE_LABEL, acceptSuggestion, acceptedText, matchText, setsText, undoAccepted, type Accepted,
} from "../../lib/suggestions";

type Sort = "count" | "total";
interface Choice {
  payee: number | null;
  category: number | null;
  tags: number[];
}
const NO_CHOICE: Choice = { payee: null, category: null, tags: [] };

/**
 * Review › Groups (DESIGN.md §8): unprocessed rows grouped by merchant key. Label a whole
 * group at once, optionally saving the label as a rule for future imports. Merchants you
 * labelled one way before come first as a "Seen before" step that labels them all and adds
 * a rule each (FEAT-0022); unpaired transfers are left to Transfers.
 */
export default function GroupsTab() {
  const labels = useLabelData();
  const [groups, setGroups] = useState<ReviewGroup[] | null>(null);
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [sort, setSort] = useState<Sort>("count");
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [choice, setChoice] = useState<Choice>(NO_CHOICE);
  const [excluded, setExcluded] = useState<Set<string>>(new Set());
  const [latest, setLatest] = useState<Transaction[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // The last action: a label (restored from `before`) or an accepted rule suggestion.
  // `ruleFor`: after labelling a merchant by hand, the rule it could become (FEAT-0010).
  // `knownRules`: rules a "Seen before" apply added (undo deletes them).
  const [undo, setUndo] = useState<
    { before?: Snapshot[]; accepted?: Accepted; knownRules?: number[]; text: string; ruleFor?: RuleDraft } | null
  >(null);
  const [xfers, setXfers] = useState<TransferSummary | null>(null);
  const [skipped, setSkipped] = useState<Set<string> | null>(null);
  const [knownHidden, setKnownHidden] = useState(false);
  const [ruleDraft, setRuleDraft] = useState<RuleDraft | null>(null);
  const payeeRef = useRef<HTMLInputElement>(null);
  const categoryRef = useRef<HTMLInputElement>(null);
  const tagRef = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    const { data, error } = await api.GET("/api/review/groups");
    if (error) setError(errorText(error));
    else setGroups(data);
    const { data: summary } = await api.GET("/api/transfers/summary");
    if (summary) setXfers(summary);
  }, []);
  useEffect(() => {
    void load();
    void api.GET("/api/accounts").then(({ data }) => data && setAccounts(data));
  }, [load]);

  const sorted = useMemo(() => {
    const g = [...(groups ?? [])];
    if (sort === "total") g.sort((a, b) => Math.abs(b.sum_cents) - Math.abs(a.sum_cents) || b.count - a.count);
    return g;
  }, [groups, sort]);
  const index = Math.max(0, sorted.findIndex((g) => g.key === selectedKey));
  const current: ReviewGroup | undefined = sorted[index];
  const { tokens } = useChartTheme();
  const totalCount = sorted.reduce((n, g) => n + g.count, 0);
  const totalSum = sorted.reduce((n, g) => n + g.sum_cents, 0);
  const acctById = useMemo(() => new Map(accounts.map((a) => [a.id, a])), [accounts]);

  // Reset the form when the selected group changes; prefill from its suggestion.
  const currentKey = current?.key;
  useEffect(() => {
    setExcluded(new Set());
    const s = current?.suggestion;
    setChoice(s ? { payee: s.payee_id ?? null, category: s.category_id ?? null, tags: [] } : NO_CHOICE);
    if (!currentKey) return setLatest([]);
    void api
      .GET("/api/transactions", {
        params: { query: { normalized_key: currentKey, label_state: "unprocessed", transfer: false, limit: 4 } },
      })
      .then(({ data }) => data && setLatest(data.items));
    // eslint-disable-next-line react-hooks/exhaustive-deps -- reset only on group change
  }, [currentKey]);

  const ids = useMemo(
    () => (current?.variants ?? []).filter((v) => !excluded.has(v.text)).flatMap((v) => v.ids),
    [current, excluded],
  );
  const labelSum = (current?.variants ?? [])
    .filter((v) => !excluded.has(v.text))
    .reduce((n, v) => n + v.sum_cents, 0);
  const hasChoice = choice.payee !== null || choice.category !== null || choice.tags.length > 0;

  // A payee with a default category fills an empty category.
  function setPayee(id: number | null) {
    const def = labels.payees.find((p) => p.id === id)?.default_category_id ?? null;
    setChoice((c) => ({ ...c, payee: id, category: c.category ?? def }));
  }

  const labelGroup = useCallback(
    async (andRule: boolean) => {
      if (!current || !ids.length || !hasChoice || busy) return;
      setBusy(true);
      const body = {
        ids,
        ...(choice.payee !== null ? { payee_id: choice.payee } : {}),
        ...(choice.category !== null ? { category_id: choice.category } : {}),
        add_tag_ids: choice.tags,
      };
      const { data, error } = await api.POST("/api/labels", { body });
      setBusy(false);
      if (error || !data) return setError(errorText(error));
      setError(null);
      const draft: RuleDraft = {
        ...emptyDraft(),
        name: current.key,
        match_value: current.key,
        set_payee_id: choice.payee,
        set_category_id: choice.category,
        add_tag_ids: choice.tags,
      };
      // Two or more rows labelled alike by hand: offer to keep doing it with a rule.
      const offer = !andRule && ids.length >= 2 && (choice.payee !== null || choice.category !== null);
      setUndo({
        before: data.before,
        text: `Labeled ${ids.length} × ${current.key}${skippedNote(data.skipped_split)}`,
        ruleFor: offer ? draft : undefined,
      });
      (document.activeElement as HTMLElement | null)?.blur(); // so ⌘Z / J K work right away
      if (andRule) setRuleDraft(draft);
      // Keep the cursor at the same position; the next group slides into it.
      const next = sorted[index + 1] ?? sorted[index - 1];
      setSelectedKey(next?.key ?? null);
      notifyLabelsChanged();
      await load();
    },
    [busy, choice, current, hasChoice, ids, index, load, sorted],
  );

  const doUndo = useCallback(async () => {
    if (!undo || busy) return;
    setBusy(true);
    const { error } = undo.knownRules
      ? await api.POST("/api/review/known/undo", { body: { rule_ids: undo.knownRules } })
      : undo.accepted
        ? await undoAccepted(undo.accepted)
        : await api.POST("/api/labels/restore", { body: { before: undo.before ?? [] } });
    setBusy(false);
    if (error) return setError(errorText(error));
    setUndo(null);
    notifyLabelsChanged();
    await load();
  }, [busy, load, undo]);

  // Keys: J/K ↑↓ move · P/C/T focus pickers · ↵ label · ⌘↵ label + rule · ⌘Z undo.
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (ruleDraft) return;
      const k = e.key.toLowerCase();
      const mod = e.metaKey || e.ctrlKey;
      // Enter on a button or link (e.g. "Open Transfers") does its own thing (BUG-0004).
      if (k === "enter" && !(e.target instanceof HTMLElement && e.target.closest("button, a"))) {
        if (fromField(e) && (e.target as HTMLElement).getAttribute("role") !== "combobox") return;
        e.preventDefault();
        void labelGroup(mod);
        return;
      }
      if (fromField(e)) return;
      if (mod && k === "z") {
        e.preventDefault();
        void doUndo();
        return;
      }
      if (mod || e.altKey) return;
      const move = (d: number) => {
        const g = sorted[Math.min(Math.max(index + d, 0), sorted.length - 1)];
        if (g) setSelectedKey(g.key);
      };
      if (k === "j" || k === "arrowdown") move(1);
      else if (k === "k" || k === "arrowup") move(-1);
      else if (k === "p") payeeRef.current?.focus();
      else if (k === "c") categoryRef.current?.focus();
      else if (k === "t") tagRef.current?.focus();
      else return;
      e.preventDefault();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [doUndo, index, labelGroup, ruleDraft, sorted]);

  // Keep the selected row visible while moving with the keyboard.
  useEffect(() => {
    document.querySelector(".groups-list tr.selected")?.scrollIntoView({ block: "nearest" });
  }, [currentKey]);

  if (groups === null) return error ? <ErrorBox message={error} /> : <div className="empty">Loading…</div>;

  const ruleSuggestion = current?.rule_suggestion ?? null;
  async function acceptRule() {
    if (!ruleSuggestion || busy) return;
    setBusy(true);
    const { data, error: err } = await acceptSuggestion(ruleSuggestion);
    setBusy(false);
    if (err || !data) return setError(errorText(err));
    setError(null);
    setUndo({ accepted: data, text: acceptedText(ruleSuggestion, data) });
    notifyLabelsChanged();
    await load();
  }
  const known = knownGroups(sorted);
  const skip = skipped ?? initiallySkipped(known);
  const chosen = known.filter((g) => !skip.has(g.key));
  const labelText = (g: ReviewGroup) =>
    [g.suggestion?.payee_id && labels.payeeName.get(g.suggestion.payee_id),
      g.suggestion?.category_id && labels.categoryName.get(g.suggestion.category_id)].filter(Boolean).join(" · ");
  async function applyKnown() {
    if (!chosen.length || busy) return;
    setBusy(true);
    const { data, error: err } = await api.POST("/api/review/known/apply", { body: { keys: chosen.map((g) => g.key) } });
    setBusy(false);
    if (err || !data) return setError(errorText(err));
    setError(null);
    setUndo({ knownRules: data.rule_ids, text: knownDoneText(data.rule_ids.length, data.changed) });
    notifyLabelsChanged();
    await load();
  }
  const acctName = (id: number) => accountLabel(acctById.get(id));
  const transfersNote = (xfers?.unpaired ?? 0) > 0 && (
    <div className="callout">
      <span>
        <span className="xfer">⇄ {xfers?.unpaired} rows that look like transfers wait in Transfers, not here.</span>
        {(xfers?.before_history?.length ?? 0) > 0 && (
          <div className="muted small">
            {beforeHistoryText(xfers?.before_history ?? [], acctName)}: import that account's older
            statements and they pair on their own.
          </div>
        )}
      </span>
      <Link to="/review/transfers">Open Transfers</Link>
    </div>
  );

  const suggestion = current?.suggestion;
  const suggestionText = suggestion
    ? [suggestion.payee_id && labels.payeeName.get(suggestion.payee_id),
      suggestion.category_id && labels.categoryName.get(suggestion.category_id)].filter(Boolean).join(" · ")
    : "";

  return (
    <>
      {error && <ErrorBox message={error} />}
      {undo && (
        <UndoBar busy={busy} onUndo={() => void doUndo()} onDismiss={() => setUndo(null)}
          extra={undo.ruleFor && (
            <button disabled={busy} title="Label this merchant the same way on every import"
              onClick={() => { setRuleDraft(undo.ruleFor ?? null); setUndo({ ...undo, ruleFor: undefined }); }}>
              Make a rule for this merchant
            </button>
          )}>
          {undo.text}
        </UndoBar>
      )}
      {transfersNote}
      {known.length > 0 && !knownHidden && (
        <section className="panel">
          <div className="panel-head">
            <span className="panel-title">
              Seen before · {known.length} merchant{known.length === 1 ? "" : "s"} · {known.reduce((n, g) => n + g.count, 0)} rows
            </span>
            <span className="chips">
              <button className="chip" onClick={() => setKnownHidden(true)} title="Hide this step until the page reloads">Not now</button>
              <button className="primary" disabled={busy || !chosen.length} onClick={() => void applyKnown()}
                title="Label these rows the way you did before, and add a rule per merchant for future imports">
                Label {chosen.reduce((n, g) => n + g.count, 0)} rows + add {chosen.length} rules
              </button>
            </span>
          </div>
          <div className="detail-body" style={{ paddingBottom: 0 }}>
            <div className="muted">
              You've labeled these merchants before, always the same way. Their new rows can get the
              same label, and a rule for each means future imports sort them on their own.
            </div>
          </div>
          <div className="scroll" style={{ maxHeight: 240 }}>
            <table className="grid">
              <thead>
                <tr>
                  <th style={{ width: 24 }}>
                    <input type="checkbox" aria-label="All" checked={chosen.length === known.length}
                      onChange={(e) => setSkipped(new Set(e.target.checked ? [] : known.map((g) => g.key)))} />
                  </th>
                  <th>Merchant</th><th>Label it gets</th><th className="num">Rows</th><th className="num">USD</th>
                  <th className="num">Reviewed before</th>
                </tr>
              </thead>
              <tbody>
                {known.map((g) => (
                  <tr key={g.key}>
                    <td>
                      <input type="checkbox" aria-label={g.key} checked={!skip.has(g.key)} onChange={(e) => {
                        const next = new Set(skip);
                        if (e.target.checked) next.delete(g.key);
                        else next.add(g.key);
                        setSkipped(next);
                      }} />
                    </td>
                    <td className="mono">{g.key}</td>
                    <td>
                      {labelText(g)}
                      {g.suggestion?.category_id == null && <span className="muted small"> · no category before</span>}
                    </td>
                    <td className="num mono">{g.count}</td>
                    <td className={`num mono ${signClass(g.sum_cents)}`}>{formatCents(g.sum_cents)}</td>
                    <td className="num mono muted">{g.suggestion?.count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
      {sorted.length === 0 ? (
        <section className="panel">
          <div className="empty">
            Every transaction is reviewed, labeled by a rule, or a transfer. New imports that no
            rule matches will appear here.
          </div>
        </section>
      ) : (
        <div className="groups-split">
          <section className="panel">
            <div className="panel-head">
              <span className="panel-title">Merchant groups</span>
              <span className="chips">
                <button className={`chip ${sort === "count" ? "active" : ""}`} onClick={() => setSort("count")}>Txns ↓</button>
                <button className={`chip ${sort === "total" ? "active" : ""}`} onClick={() => setSort("total")}>Total ↓</button>
              </span>
            </div>
            <div className="scroll groups-list" style={{ maxHeight: "calc(100vh - 260px)" }}>
              <table className="grid">
                <thead>
                  <tr><th>Merchant group</th><th className="num">Txns</th><th className="num">USD</th><th>Span</th></tr>
                </thead>
                <tbody>
                  {sorted.map((g) => (
                    <tr key={g.key} className={`selectable ${g.key === current?.key ? "selected" : ""}`}
                      onClick={() => setSelectedKey(g.key)}>
                      <td className="group-cell">
                        <span className="mono">{g.key}</span>
                        {g.transfer_like ? (
                          <span className="hint xfer">⇄ transfer-like · see Transfers</span>
                        ) : g.suggestion ? (
                          <span className="hint accent-text">
                            {[g.suggestion.payee_id && labels.payeeName.get(g.suggestion.payee_id),
                              g.suggestion.category_id && labels.categoryName.get(g.suggestion.category_id)]
                              .filter(Boolean).join(" · ")}
                          </span>
                        ) : g.variants.length > 1 ? (
                          <span className="hint">{g.variants.length} variants</span>
                        ) : null}
                      </td>
                      <td className="num mono">{g.count}</td>
                      <td className={`num mono ${signClass(g.sum_cents)}`}>{formatCents(g.sum_cents)}</td>
                      <td className="mono muted">{monthSpan(g.first_date, g.last_date)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="panel-foot mono">
              <span>{sorted.length} groups · unprocessed, transfers aside</span>
              <span>{totalCount.toLocaleString()} · {formatCents(totalSum)}</span>
            </div>
          </section>

          {current && (
            <section className="panel group-detail">
              <div className="panel-head">
                <span className="mono group-title">{current.key}</span>
                <span className="mono muted">J/K next</span>
              </div>
              <div className="detail-body">
                <div className="mono muted">
                  {current.count} txns · <span className={signClass(current.sum_cents)}>{formatCents(current.sum_cents)}</span> ·{" "}
                  {current.first_date} → {current.last_date} ·{" "}
                  {current.account_ids.map((a) => accountLabel(acctById.get(a))).join(", ")}
                </div>
                {current.transfer_like && (
                  <div className="callout">
                    <span className="xfer">⇄ These look like transfers between accounts.</span>
                    <Link to="/review/transfers">Open Transfers</Link>
                  </div>
                )}
                <div className="pickers">
                  <label>Payee <span className="kbd">P</span>
                    <PayeePicker inputRef={payeeRef} value={choice.payee} onChange={setPayee} onError={setError} />
                  </label>
                  <label>Category <span className="kbd">C</span>
                    <CategoryPicker inputRef={categoryRef} value={choice.category}
                      onChange={(v) => setChoice((c) => ({ ...c, category: v }))} onError={setError} />
                  </label>
                  <label>Tags <span className="kbd">T</span>
                    <TagPicker inputRef={tagRef} value={choice.tags}
                      onChange={(v) => setChoice((c) => ({ ...c, tags: v }))} onError={setError} />
                  </label>
                </div>
                {ruleSuggestion && (
                  <div className="callout" style={{ padding: "8px 16px" }}>
                    <span>
                      <div>
                        Suggested rule: <span className="mono">{matchText(ruleSuggestion)}</span> →{" "}
                        {setsText(ruleSuggestion, (id) => labels.payeeName.get(id), (id) => labels.categoryName.get(id))}
                      </div>
                      <div className="muted small">
                        {ruleSuggestion.count} rows
                        {ruleSuggestion.keys.length > 1 ? ` across ${ruleSuggestion.keys.length} merchant keys` : ""}
                        {" "}· {SOURCE_LABEL[ruleSuggestion.source]}
                      </div>
                    </span>
                    <span className="chips" style={{ whiteSpace: "nowrap", flexShrink: 0 }}>
                      <Link to="/rules?view=suggestions">All suggestions</Link>
                      <button className="primary" disabled={busy} onClick={() => void acceptRule()}>Accept rule</button>
                    </span>
                  </div>
                )}
                {suggestion && suggestionText && (
                  <div className="muted">
                    From {suggestion.count} reviewed:{" "}
                    <button className="chip" onClick={() => setChoice({
                      payee: suggestion.payee_id ?? null, category: suggestion.category_id ?? null, tags: choice.tags,
                    })}>{suggestionText}</button>
                  </div>
                )}
                <div className="chips">
                  <button className="primary" disabled={busy || !hasChoice || !ids.length} onClick={() => void labelGroup(false)}>
                    Label {ids.length} <span className="kbd">↵</span>
                  </button>
                  <button disabled={busy || !hasChoice || !ids.length} onClick={() => void labelGroup(true)}>
                    Label + save as rule <span className="kbd">⌘↵</span>
                  </button>
                </div>

                <div className="panel-title">Description variants</div>
                <table className="grid">
                  <tbody>
                    {current.variants.map((v) => (
                      <tr key={v.text}>
                        <td style={{ width: 24 }}>
                          <input type="checkbox" checked={!excluded.has(v.text)} onChange={(e) => {
                            const next = new Set(excluded);
                            if (e.target.checked) next.delete(v.text);
                            else next.add(v.text);
                            setExcluded(next);
                          }} />
                        </td>
                        <td className="mono desc" title={v.text}>{v.text}</td>
                        <td className="num mono">{v.count}</td>
                        <td className={`num mono ${signClass(v.sum_cents)}`}>{formatCents(v.sum_cents)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <div className="mono muted">
                  Labeling {ids.length} of {current.count} · {formatCents(labelSum)}
                  {current.count - ids.length > 0 && ` · ${current.count - ids.length} left in group`}
                </div>

                {(current.monthly?.length ?? 0) > 1 && (
                  <>
                    <div className="panel-title">By month</div>
                    <EChart option={groupMonthlyOption(current.monthly ?? [], tokens)} height={120} />
                  </>
                )}

                <div className="panel-title">Latest</div>
                <table className="grid">
                  <tbody>
                    {latest.map((t) => (
                      <tr key={t.id} className={t.status === "pending" ? "pending" : ""}>
                        <td className="mono">{t.posted_date}</td>
                        <td className="acct-cell" title={accountTitle(acctById.get(t.account_id))}>{accountLabel(acctById.get(t.account_id))}</td>
                        <td className="mono desc" title={t.raw_description}>{t.raw_description}</td>
                        <td className={`num mono ${signClass(t.amount_cents)}`}>{formatCents(t.amount_cents)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}
        </div>
      )}

      {ruleDraft && (
        <Dialog title="Save as rule" wide onClose={() => setRuleDraft(null)}>
          <RuleEditor
            initial={ruleDraft}
            accounts={accounts}
            onCancel={() => setRuleDraft(null)}
            onSaved={() => {
              setRuleDraft(null);
              void load();
            }}
          />
        </Dialog>
      )}
    </>
  );
}
