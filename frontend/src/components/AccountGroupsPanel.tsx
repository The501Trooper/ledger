import { useEffect, useState, type FormEvent } from "react";
import { api, errorText, type Account } from "../api/client";
import { accountLabel } from "../lib/accounts";
import { moveGroup, notifyGroupsChanged, useAccountGroups, type AccountGroup } from "../lib/scope";
import Dialog from "./Dialog";

/**
 * Settings › Accounts › Groups (FEAT-0016): named sets of accounts that scope Income,
 * Spending, Net worth and Budgets. One group can be the default the pages start on.
 */
export default function AccountGroupsPanel({ accounts, onError }: {
  accounts: Account[];
  onError: (message: string | null) => void;
}) {
  const { groups } = useAccountGroups();
  const [name, setName] = useState("");
  const [confirm, setConfirm] = useState<{ group: AccountGroup; budgets: number } | null>(null);
  // One change at a time, until the refreshed groups arrive: each edit sends the whole
  // member list, so a second click on stale data would undo the first.
  const [busy, setBusy] = useState(false);
  useEffect(() => setBusy(false), [groups]);

  async function run(fn: () => Promise<{ error?: unknown }>) {
    setBusy(true);
    const { error } = await fn();
    if (error) setBusy(false); // the refetch below may return the same list: unlock now
    onError(error ? errorText(error) : null);
    notifyGroupsChanged();
    // Budgets, nav counts and every analytics page depend on the groups.
    window.dispatchEvent(new Event("ledger:budgets-changed"));
    return !error;
  }

  const patch = (g: AccountGroup, body: { name?: string; account_ids?: number[]; is_default?: boolean }) =>
    run(() => api.PATCH("/api/account-groups/{group_id}", { params: { path: { group_id: g.id } }, body }));

  /** Move a group up or down the picker's order. */
  function move(index: number, dir: -1 | 1) {
    const changes = moveGroup(groups, index, dir);
    if (changes.length === 0) return;
    void run(async () => {
      for (const c of changes) {
        const r = await api.PATCH("/api/account-groups/{group_id}", { params: { path: { group_id: c.id } }, body: { sort: c.sort } });
        if (r.error) return r;
      }
      return {};
    });
  }

  function toggle(g: AccountGroup, accountId: number) {
    const ids = new Set(g.account_ids);
    if (ids.has(accountId)) ids.delete(accountId);
    else ids.add(accountId);
    void patch(g, { account_ids: [...ids] });
  }

  async function create(e: FormEvent) {
    e.preventDefault();
    const ok = await run(() => api.POST("/api/account-groups", {
      body: { name, account_ids: [], is_default: groups.length === 0 },
    }));
    if (ok) setName("");
  }

  async function askDelete(g: AccountGroup) {
    const { data, error } = await api.GET("/api/account-groups/{group_id}/impact", { params: { path: { group_id: g.id } } });
    if (error) return onError(errorText(error));
    setConfirm({ group: g, budgets: data.budgets });
  }

  return (
    <section className="panel">
      <div className="panel-head">
        <span className="panel-title">Groups</span>
        <span className="mono muted">totals for a group count money moved in and out of it; transfers inside it don't</span>
      </div>
      {groups.length === 0 ? (
        <div className="empty">No groups yet. Every page shows all accounts. Add a group (e.g. Joint) below.</div>
      ) : (
        <div className="scroll">
          <table className="grid">
            <thead>
              <tr>
                <th>Group</th>
                {accounts.map((a) => <th key={a.id} className="num mono" title={a.name}>{a.kind === "external" ? "↗ " : ""}{accountLabel(a)}</th>)}
                <th title="The group every page starts on">Default</th><th />
              </tr>
            </thead>
            <tbody>
              {groups.map((g, i) => (
                <tr key={g.id}>
                  <td>
                    <input defaultValue={g.name} key={g.name} aria-label="Group name" disabled={busy}
                      onBlur={(e) => e.target.value.trim() && e.target.value !== g.name && void patch(g, { name: e.target.value })} />
                  </td>
                  {accounts.map((a) => (
                    <td key={a.id} className="num">
                      <input type="checkbox" aria-label={`${a.name} in ${g.name}`} checked={g.account_ids.includes(a.id)} disabled={busy}
                        onChange={() => toggle(g, a.id)} />
                    </td>
                  ))}
                  <td>
                    <input type="radio" name="default-group" aria-label={`${g.name} is the default`} checked={g.is_default} disabled={busy}
                      onChange={() => void patch(g, { is_default: true })} />
                    {g.is_default && <button className="link" onClick={() => void patch(g, { is_default: false })}> clear</button>}
                  </td>
                  <td className="num">
                    <button title="Move up" aria-label={`Move ${g.name} up`} disabled={busy || i === 0} onClick={() => move(i, -1)}>↑</button>
                    <button title="Move down" aria-label={`Move ${g.name} down`} disabled={busy || i === groups.length - 1} onClick={() => move(i, 1)}>↓</button>{" "}
                    <button className="danger" onClick={() => void askDelete(g)}>Delete</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <form className="toolbar" onSubmit={(e) => void create(e)}>
        <label>New group <input value={name} required onChange={(e) => setName(e.target.value)} placeholder="Joint" /></label>
        <button type="submit" className="primary">Add group</button>
      </form>

      {confirm && (
        <Dialog title={`Delete group "${confirm.group.name}"?`} onClose={() => setConfirm(null)}>
          <div className="detail-body">
            {confirm.budgets} budgets for this group are removed. Transactions and accounts are not affected.
          </div>
          <div className="actions-row">
            <button onClick={() => setConfirm(null)}>Cancel <span className="kbd">esc</span></button>
            <button className="destructive" onClick={() => {
              const g = confirm.group;
              setConfirm(null);
              void run(() => api.DELETE("/api/account-groups/{group_id}", { params: { path: { group_id: g.id } } }));
            }}>Delete group</button>
          </div>
        </Dialog>
      )}
    </section>
  );
}
