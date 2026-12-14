import { Fragment, useCallback, useEffect, useState, type FormEvent } from "react";
import { api, errorText, type Account, type AccountKind, type AccountUpdate } from "../api/client";
import AccountGroupsPanel from "../components/AccountGroupsPanel";
import ErrorBox from "../components/ErrorBox";
import LoanDetails from "../components/LoanDetails";
import Page from "../components/Page";
import { accountLabel } from "../lib/accounts";
import { formatCents, parseDollarsToCents } from "../lib/money";

const KINDS: AccountKind[] = ["checking", "savings", "credit", "external", "liability"];

export default function AccountsPage() {
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [openLoan, setOpenLoan] = useState<number | null>(null);
  const [form, setForm] = useState({ last4: "", name: "", kind: "checking" as AccountKind });

  const load = useCallback(async () => {
    const { data, error } = await api.GET("/api/accounts");
    if (error) setError(errorText(error));
    else setAccounts(data);
  }, []);
  useEffect(() => {
    void load();
  }, [load]);

  async function create(e: FormEvent) {
    e.preventDefault();
    const { error } = await api.POST("/api/accounts", { body: { ...form, last4: form.last4 || null } });
    if (error) return setError(errorText(error));
    setError(null);
    setForm({ last4: "", name: "", kind: "checking" });
    await load();
  }

  async function patch(id: number, body: AccountUpdate) {
    const { error } = await api.PATCH("/api/accounts/{account_id}", {
      params: { path: { account_id: id } },
      body,
    });
    setError(error ? errorText(error) : null);
    await load();
  }

  return (
    <Page title="Accounts" context={`${accounts.length} accounts`}>
      {error && <ErrorBox message={error} />}
      <section className="panel">
        <div className="panel-head">
          <span className="panel-title">Add account</span>
        </div>
        <form className="toolbar" onSubmit={create}>
          <label>
            Last 4{form.kind === "liability" ? " (optional)" : ""}
            <input className="num" value={form.last4} maxLength={4} required={form.kind !== "liability"} size={6}
              onChange={(e) => setForm({ ...form, last4: e.target.value })} />
          </label>
          <label>
            Name
            <input value={form.name} required
              onChange={(e) => setForm({ ...form, name: e.target.value })} />
          </label>
          <label>
            Kind
            <select value={form.kind}
              onChange={(e) => setForm({ ...form, kind: e.target.value as AccountKind })}>
              {KINDS.map((k) => <option key={k}>{k}</option>)}
            </select>
          </label>
          <button type="submit" className="primary">Add account</button>
        </form>
      </section>
      <section className="panel">
        <div className="panel-head">
          <span className="panel-title">Accounts</span>
          <span className="mono muted">External accounts are transfer targets without data files</span>
        </div>
        {accounts.length === 0 ? (
          <div className="empty">No accounts yet. Add one above, or it will be suggested when you import a file.</div>
        ) : (
          <table className="grid">
            <thead>
              <tr>
                <th>Account</th><th>Name</th><th>Kind</th>
                <th className="num" title="Signed: money owed on a card is negative. The balance at the start of the opening date, or before the first row when there is no date.">Opening balance USD (owed is −)</th><th>Opening date</th>
              </tr>
            </thead>
            <tbody>
              {accounts.map((a) => (
                <Fragment key={a.id}>
                <tr>
                  <td className="mono">{a.kind === "external" ? "↗ " : ""}{accountLabel(a)}</td>
                  <td>
                    <input defaultValue={a.name}
                      onBlur={(e) => e.target.value !== a.name && patch(a.id, { name: e.target.value })} />
                  </td>
                  <td>
                    <select value={a.kind}
                      onChange={(e) => patch(a.id, { kind: e.target.value as AccountKind })}>
                      {KINDS.map((k) => <option key={k}>{k}</option>)}
                    </select>
                  </td>
                  <td className="num">
                    <input className="num" size={12}
                      defaultValue={formatCents(a.opening_balance_cents, { plus: false })}
                      onBlur={(e) => {
                        const cents = parseDollarsToCents(e.target.value);
                        if (cents === null) return setError("Opening balance must be an amount like 1234.56");
                        if (cents !== a.opening_balance_cents) void patch(a.id, { opening_balance_cents: cents });
                      }} />
                  </td>
                  <td>
                    <input type="date" defaultValue={a.opening_balance_date ?? ""}
                      onChange={(e) => patch(a.id, { opening_balance_date: e.target.value || null })} />
                  </td>
                </tr>
                {a.kind === "liability" && (
                  <tr>
                    <td colSpan={5}>
                      <button aria-expanded={openLoan === a.id}
                        onClick={() => setOpenLoan(openLoan === a.id ? null : a.id)}>
                        Loan details {openLoan === a.id ? "\u25be" : "\u25b8"}
                      </button>
                      {openLoan === a.id && <LoanDetails account={a} onPatch={patch} onError={setError} />}
                    </td>
                  </tr>
                )}
                </Fragment>
              ))}
            </tbody>
          </table>
        )}
      </section>
      <AccountGroupsPanel accounts={accounts} onError={setError} />
    </Page>
  );
}
