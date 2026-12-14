import { useEffect, useState, type ReactNode } from "react";
import { Link, useParams } from "react-router-dom";
import { api, errorText } from "../api/client";
import type { components } from "../api/schema";
import EChart, { useChartTheme } from "../components/EChart";
import ErrorBox from "../components/ErrorBox";
import Page from "../components/Page";
import { accountLabel, accountOption, useAccountLabelMode } from "../lib/accounts";
import { balanceOption, principalInterestOption } from "../lib/charts";
import { useAccounts } from "../lib/filters";
import { formatApr } from "../lib/loans";
import { formatCents, formatDate, formatUsd } from "../lib/money";

type Loan = components["schemas"]["LoanOut"];

const Muted = ({ children }: { children: string }) => <div className="empty">{children}</div>;

function Stat({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div style={{ minWidth: 160 }}>
      <div className="muted small">{label}</div>
      <div className="mono" style={{ fontSize: 20 }}>{children}</div>
    </div>
  );
}

const row = { padding: "12px", display: "flex", gap: 32, flexWrap: "wrap" } as const;

/** Loan progress (FEAT-0018, spec "Progress view"): each item shows only when its data
 * exists, else a muted reason. Nothing is guessed. */
export default function LoanPage() {
  const id = Number(useParams().accountId);
  const { tokens } = useChartTheme();
  const accounts = useAccounts();
  useAccountLabelMode(); // re-render when the label setting changes
  const [loan, setLoan] = useState<Loan | null>(null);
  const [hasFile, setHasFile] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true; // ignore responses for a superseded account
    setLoan(null);
    setError(null);
    setHasFile(false);
    void api.GET("/api/loans/{account_id}", { params: { path: { account_id: id } } }).then(({ data, error: err }) => {
      if (!live) return;
      if (err) setError(errorText(err));
      else setLoan((data as Loan | undefined) ?? null); // the generated response type loosens `points` to arrays
    });
    // Whether a lender's file was imported comes from Balances: `source` is "loan" then.
    void api.GET("/api/analytics/balances", { params: { query: { account_id: id } } }).then(({ data }) => {
      if (live) setHasFile(data?.accounts.some((a) => a.account_id === id && a.source === "loan") ?? false);
    });
    return () => {
      live = false;
    };
  }, [id]);

  if (error) return <Page title="Loan"><ErrorBox message={error} /></Page>;
  if (!loan) return <Page title="Loan" />;

  const a = loan.account;
  const owed = loan.current_cents === null ? null : -loan.current_cents;
  const points = loan.points.map(([date, c]) => ({ date, balance_cents: -c })); // owed, so the line comes down
  const byId = new Map(accounts.map((x) => [x.id, x]));
  const split = loan.payments.filter((p) => p.principal_cents != null && p.interest_cents != null);
  const meta = [a.subtype, a.interest_rate_bps != null ? `${formatApr(a.interest_rate_bps)} APR` : null,
    a.opened_on ? `opened ${a.opened_on}` : null].filter(Boolean).join(" · ");

  return (
    <Page title={accountLabel(a)} context={meta || undefined} actions={<Link to="/balances">← Balances</Link>}>
      <section className="panel">
        <div className="panel-head">
          <span className="panel-title">Left to pay</span>
          {loan.paid_off_on && <span className="mono pos">Paid off {loan.paid_off_on}</span>}
        </div>
        {owed === null ? <Muted>No balance yet — add a value</Muted> : (
          <div style={row}>
            <Stat label="Left to pay">{formatUsd(owed)}</Stat>
            {loan.current_as_of && <Stat label="As of">{loan.current_as_of}</Stat>}
            {loan.paid_off_pct != null
              ? <Stat label="Paid off">{Math.round(Math.max(0, Math.min(1, loan.paid_off_pct)) * 100)}%</Stat>
              : <Muted>Add the original amount to see progress</Muted>}
          </div>
        )}
      </section>

      <section className="panel">
        <div className="panel-head"><span className="panel-title">Balance over time</span></div>
        <div style={{ padding: "8px 12px" }}>
          {points.length > 0
            ? <EChart option={balanceOption([{ name: "Owed", points }], tokens, { area: true })} height={260} />
            : <Muted>No balance yet — add a value</Muted>}
        </div>
      </section>

      <section className="panel">
        <div className="panel-head"><span className="panel-title">Paid so far</span></div>
        {loan.linked.count > 0 ? (
          <div style={row}>
            <Stat label={loan.linked.first_date ? `since ${loan.linked.first_date}` : "Paid so far"}>{formatUsd(loan.linked.total_cents)}</Stat>
            <Stat label="Payments">{loan.linked.count}</Stat>
            {loan.linked.last_date && <Stat label="Last payment">{loan.linked.last_date}</Stat>}
          </div>
        ) : <Muted>No payments linked yet</Muted>}
      </section>

      {(loan.parts || hasFile) && (
        <section className="panel">
          <div className="panel-head"><span className="panel-title">Principal vs interest</span></div>
          {loan.parts ? (
            <>
              <div style={row}>
                <Stat label="Principal">{formatUsd(loan.parts.principal_cents)}</Stat>
                <Stat label="Interest">{formatUsd(loan.parts.interest_cents)}</Stat>
                {loan.parts.fees_cents !== 0 && <Stat label="Fees">{formatUsd(loan.parts.fees_cents)}</Stat>}
              </div>
              <div style={{ padding: "8px 12px" }}>
                <EChart option={principalInterestOption(split, tokens)} height={220} />
              </div>
            </>
          ) : <Muted>Your lender's file doesn't split payments</Muted>}
        </section>
      )}

      {loan.payments.length > 0 && (
        <section className="panel">
          <div className="panel-head"><span className="panel-title">Payments</span></div>
          <table className="grid">
            <thead>
              <tr>
                <th>Date</th><th className="num">Amount</th><th>From</th><th>Linked</th>
                {loan.parts && <><th className="num">Principal</th><th className="num">Interest</th></>}
              </tr>
            </thead>
            <tbody>
              {loan.payments.map((p) => {
                const from = p.from_account_id != null ? byId.get(p.from_account_id) : undefined;
                return (
                  <tr key={p.txn_id}>
                    <td className="mono">{formatDate(p.date)}</td>
                    <td className="num mono">{formatCents(p.amount_cents, { plus: false })}</td>
                    <td>{from ? accountOption(from) : <span className="muted">—</span>}</td>
                    <td className="muted">{p.method ?? ""}</td>
                    {loan.parts && <>
                      <td className="num mono">{p.principal_cents != null ? formatCents(p.principal_cents, { plus: false }) : ""}</td>
                      <td className="num mono">{p.interest_cents != null ? formatCents(p.interest_cents, { plus: false }) : ""}</td>
                    </>}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </section>
      )}
    </Page>
  );
}
