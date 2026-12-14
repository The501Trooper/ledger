import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api, errorText, type Payee, type Tag } from "../api/client";
import Dialog from "../components/Dialog";
import ErrorBox from "../components/ErrorBox";
import { CategoryPicker } from "../components/LabelPickers";
import Page from "../components/Page";
import { reloadLabels, useLabelData } from "../lib/labelStore";
import { notifyLabelsChanged } from "../lib/review";
import type { components } from "../api/schema";

type GroupImpact = components["schemas"]["CategoryGroupImpactOut"];

/** Rename on blur/Enter when the text changed; Esc restores. */
function InlineName({ value, onSave, className }: { value: string; onSave: (v: string) => void; className?: string }) {
  return (
    <input className={`inline-name ${className ?? ""}`} defaultValue={value} key={value} maxLength={200}
      onBlur={(e) => {
        const v = e.target.value.trim();
        if (v && v !== value) onSave(v);
        else e.target.value = value;
      }}
      onKeyDown={(e) => {
        if (e.key === "Enter") (e.target as HTMLInputElement).blur();
        if (e.key === "Escape") {
          (e.target as HTMLInputElement).value = value;
          (e.target as HTMLInputElement).blur();
        }
      }} />
  );
}

/**
 * Settings › Categories & tags: category groups and categories (rename, add, archive),
 * payees (rename, default category, delete) and tags (add, rename, delete).
 */
export default function LabelsPage() {
  const labels = useLabelData();
  const [error, setError] = useState<string | null>(null);
  const [newGroup, setNewGroup] = useState({ name: "", kind: "expense" as "expense" | "income" });
  const [newCat, setNewCat] = useState<Record<number, string>>({});
  const [newTag, setNewTag] = useState("");
  const [newPayee, setNewPayee] = useState("");
  const [confirm, setConfirm] = useState<{ kind: "payee"; item: Payee } | { kind: "tag"; item: Tag } | null>(null);
  const [showArchived, setShowArchived] = useState(false);
  // FEAT-0017: deleting a category group, confirmed with what it changes.
  const [groupDelete, setGroupDelete] = useState<{ id: number; name: string; impact: GroupImpact } | null>(null);

  async function askDeleteGroup(id: number, name: string) {
    const { data, error } = await api.GET("/api/category-groups/{group_id}/impact", { params: { path: { group_id: id } } });
    if (error) return setError(errorText(error));
    setGroupDelete({ id, name, impact: data });
  }

  async function run(fn: () => Promise<{ error?: unknown }>) {
    const { error } = await fn();
    setError(error ? errorText(error) : null);
    await reloadLabels();
    notifyLabelsChanged();
  }

  const submit = (fn: () => void) => (e: FormEvent) => {
    e.preventDefault();
    fn();
  };

  return (
    <Page title="Categories & tags" context="labels for payee, category and tags · archived categories keep their rows">
      {error && <ErrorBox message={error} />}
      <div className="labels-split">
        <section className="panel">
          <div className="panel-head">
            <span className="panel-title">Categories</span>
            <label className="check"><input type="checkbox" checked={showArchived}
              onChange={(e) => setShowArchived(e.target.checked)} /> show archived</label>
          </div>
          {labels.groups.map((g) => (
            <div key={g.id} className="cat-group">
              <div className="cat-group-head">
                <InlineName value={g.name} className="group-name" onSave={(name) => void run(() =>
                  api.PATCH("/api/category-groups/{group_id}", { params: { path: { group_id: g.id } }, body: { name } }))} />
                <select value={g.kind} onChange={(e) => void run(() => api.PATCH("/api/category-groups/{group_id}", {
                  params: { path: { group_id: g.id } }, body: { kind: e.target.value as "expense" | "income" },
                }))}>
                  <option value="expense">expense</option>
                  <option value="income">income</option>
                </select>
                <button className="danger" title="Delete this group; its rows become Uncategorized"
                  onClick={() => void askDeleteGroup(g.id, g.name)}>Delete</button>
              </div>
              <table className="grid">
                <tbody>
                  {(g.categories ?? []).filter((c) => showArchived || !c.archived).map((c) => (
                    <tr key={c.id} className={c.archived ? "disabled-row" : ""}>
                      <td><InlineName value={c.name} onSave={(name) => void run(() =>
                        api.PATCH("/api/categories/{category_id}", { params: { path: { category_id: c.id } }, body: { name } }))} /></td>
                      <td className="num mono">
                        {c.usage ? <Link to={`/review/grid?category_id=${c.id}`}>{c.usage}</Link> : <span className="muted">0</span>}
                      </td>
                      <td className="num">
                        <button className="chip" onClick={() => void run(() => api.PATCH("/api/categories/{category_id}", {
                          params: { path: { category_id: c.id } }, body: { archived: !c.archived },
                        }))}>{c.archived ? "Restore" : "Archive"}</button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <form className="add-row" onSubmit={submit(() => {
                const name = (newCat[g.id] ?? "").trim();
                if (!name) return;
                setNewCat({ ...newCat, [g.id]: "" });
                void run(() => api.POST("/api/categories", { body: { group_id: g.id, name } }));
              })}>
                <input placeholder={`+ category in ${g.name}`} value={newCat[g.id] ?? ""}
                  onChange={(e) => setNewCat({ ...newCat, [g.id]: e.target.value })} />
              </form>
            </div>
          ))}
          <form className="add-row panel-foot" onSubmit={submit(() => {
            if (!newGroup.name.trim()) return;
            const body = { name: newGroup.name.trim(), kind: newGroup.kind };
            setNewGroup({ ...newGroup, name: "" });
            void run(() => api.POST("/api/category-groups", { body }));
          })}>
            <input placeholder="+ new group" value={newGroup.name} onChange={(e) => setNewGroup({ ...newGroup, name: e.target.value })} />
            <select value={newGroup.kind} onChange={(e) => setNewGroup({ ...newGroup, kind: e.target.value as "expense" | "income" })}>
              <option value="expense">expense</option>
              <option value="income">income</option>
            </select>
            <button type="submit">Add group</button>
          </form>
        </section>

        <div className="stack">
          <section className="panel">
            <div className="panel-head">
              <span className="panel-title">Payees</span>
              <span className="mono muted">{labels.payees.length}</span>
            </div>
            <div className="scroll">
              <table className="grid">
                <thead><tr><th>Name</th><th>Default category</th><th className="num">Rows</th><th /></tr></thead>
                <tbody>
                  {labels.payees.map((p) => (
                    <tr key={p.id}>
                      <td><InlineName value={p.name} onSave={(name) => void run(() =>
                        api.PATCH("/api/payees/{payee_id}", { params: { path: { payee_id: p.id } }, body: { name } }))} /></td>
                      <td>
                        <CategoryPicker value={p.default_category_id ?? null} onError={setError}
                          onChange={(v) => void run(() => api.PATCH("/api/payees/{payee_id}", {
                            params: { path: { payee_id: p.id } }, body: { default_category_id: v },
                          }))} />
                      </td>
                      <td className="num mono">
                        {p.usage ? <Link to={`/review/grid?payee_id=${p.id}`}>{p.usage}</Link> : <span className="muted">0</span>}
                      </td>
                      <td className="num"><button className="chip danger" onClick={() => setConfirm({ kind: "payee", item: p })}>Delete</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <form className="add-row panel-foot" onSubmit={submit(() => {
              const name = newPayee.trim();
              if (!name) return;
              setNewPayee("");
              void run(() => api.POST("/api/payees", { body: { name } }));
            })}>
              <input placeholder="+ payee" value={newPayee} onChange={(e) => setNewPayee(e.target.value)} />
            </form>
          </section>

          <section className="panel">
            <div className="panel-head">
              <span className="panel-title">Tags</span>
              <span className="mono muted">{labels.tags.length}</span>
            </div>
            <table className="grid">
              <tbody>
                {labels.tags.map((t) => (
                  <tr key={t.id}>
                    <td><InlineName value={t.name} onSave={(name) => void run(() =>
                      api.PATCH("/api/tags/{tag_id}", { params: { path: { tag_id: t.id } }, body: { name } }))} /></td>
                    <td className="num mono">
                      {t.usage ? <Link to={`/review/grid?tag_id=${t.id}`}>{t.usage}</Link> : <span className="muted">0</span>}
                    </td>
                    <td className="num"><button className="chip danger" onClick={() => setConfirm({ kind: "tag", item: t })}>Delete</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
            <form className="add-row panel-foot" onSubmit={submit(() => {
              const name = newTag.trim().replace(/^#/, "");
              if (!name) return;
              setNewTag("");
              void run(() => api.POST("/api/tags", { body: { name } }));
            })}>
              <input placeholder="+ tag" value={newTag} onChange={(e) => setNewTag(e.target.value)} />
            </form>
          </section>
        </div>
      </div>

      {confirm && (
        <Dialog title={`Delete ${confirm.kind} "${confirm.item.name}"?`} onClose={() => setConfirm(null)}>
          <div className="detail-body">
            {confirm.item.usage ?? 0} transactions lose this {confirm.kind}; their other labels are kept.
            Rules that set it stop setting it.
          </div>
          <div className="actions-row">
            <button onClick={() => setConfirm(null)}>Cancel <span className="kbd">esc</span></button>
            <button className="destructive" onClick={() => {
              const c = confirm;
              setConfirm(null);
              void run(() => c.kind === "payee"
                ? api.DELETE("/api/payees/{payee_id}", { params: { path: { payee_id: c.item.id } } })
                : api.DELETE("/api/tags/{tag_id}", { params: { path: { tag_id: c.item.id } } }));
            }}>Delete</button>
          </div>
        </Dialog>
      )}
      {groupDelete && (
        <Dialog title={`Delete category group "${groupDelete.name}"?`} onClose={() => setGroupDelete(null)}>
          <div className="detail-body">
            {groupDelete.impact.categories} categories are deleted.{" "}
            {groupDelete.impact.transactions} transactions become Uncategorized. Rows you reviewed keep their payee,
            tags and notes; rows your rules labelled are labelled again by the rules.{" "}
            {groupDelete.impact.rules} rules stop setting these categories (a rule with nothing left to set is
            turned off).{" "}
            {groupDelete.impact.budgets} budgets are removed.
          </div>
          <div className="actions-row">
            <button onClick={() => setGroupDelete(null)}>Cancel <span className="kbd">esc</span></button>
            <button className="destructive" onClick={() => {
              const g = groupDelete;
              setGroupDelete(null);
              void run(() => api.DELETE("/api/category-groups/{group_id}", { params: { path: { group_id: g.id } } }))
                .then(() => window.dispatchEvent(new Event("ledger:budgets-changed")));
            }}>Delete group</button>
          </div>
        </Dialog>
      )}
    </Page>
  );
}
