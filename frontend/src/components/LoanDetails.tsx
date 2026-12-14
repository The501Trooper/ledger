import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, errorText, type Account, type AccountUpdate } from "../api/client";
import { formatApr, parseApr, parseOwed } from "../lib/loans";
import { formatCents, parseDollarsToCents } from "../lib/money";

type Valuation = { as_of: string; value_cents: number; note: string | null };
type Preview = { count: number; samples: string[] };

const todayIso = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};

/** Loan fields, payment match key and the owed-amount values for one liability account (FEAT-0018). */
export default function LoanDetails({ account, onPatch, onError }: {
  account: Account;
  onPatch: (id: number, body: AccountUpdate) => Promise<void>;
  onError: (message: string | null) => void;
}) {
  const id = account.id;
  const [key, setKey] = useState(account.payment_match_key ?? "");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [values, setValues] = useState<Valuation[]>([]);
  const [draft, setDraft] = useState({ as_of: todayIso(), owed: "", note: "" });

  const loadValues = useCallback(async () => {
    const { data, error } = await api.GET("/api/accounts/{account_id}/valuations", { params: { path: { account_id: id } } });
    if (error) onError(errorText(error));
    else setValues(data);
  }, [id, onError]);
  useEffect(() => {
    void loadValues();
  }, [loadValues]);

  // Debounced count of the payments the key would pick up.
  useEffect(() => {
    if (!key.trim()) {
      setPreview(null);
      return;
    }
    let cancelled = false;
    const t = setTimeout(async () => {
      const { data } = await api.GET("/api/accounts/{account_id}/match-preview", {
        params: { path: { account_id: id }, query: { key } },
      });
      if (!cancelled) setPreview(data ?? null);
    }, 300);
    return () => {
      cancelled = true;
      clearTimeout(t);
    };
  }, [id, key]);

  // After a save the account reloads with the key normalized; show that value.
  useEffect(() => {
    setKey(account.payment_match_key ?? "");
  }, [account.payment_match_key]);

  async function saveValue() {
    const cents = parseOwed(draft.owed);
    if (cents === null) return onError("Amount owed must be a positive amount like 1234.56");
    const { error } = await api.PUT("/api/accounts/{account_id}/valuations", {
      params: { path: { account_id: id } },
      body: { as_of: draft.as_of, value_cents: cents, note: draft.note.trim() || null },
    });
    if (error) return onError(errorText(error));
    onError(null);
    setDraft({ as_of: todayIso(), owed: "", note: "" });
    await loadValues();
  }

  async function removeValue(asOf: string) {
    const { error } = await api.DELETE("/api/accounts/{account_id}/valuations/{as_of}", {
      params: { path: { account_id: id, as_of: asOf } },
    });
    onError(error ? errorText(error) : null);
    await loadValues();
  }

  return (
    <div className="loan-details">
      <div className="toolbar">
        <label>
          Subtype
          <input defaultValue={account.subtype ?? ""} size={12} placeholder="auto, student…"
            onBlur={(e) => e.target.value.trim() !== (account.subtype ?? "") && void onPatch(id, { subtype: e.target.value.trim() || null })} />
        </label>
        <label>
          Original amount USD
          <input className="num" size={12}
            defaultValue={account.original_amount_cents == null ? "" : formatCents(account.original_amount_cents, { plus: false })}
            onBlur={(e) => {
              const text = e.target.value.trim();
              const cents = text ? parseDollarsToCents(text) : null;
              if (text && cents === null) return onError("Original amount must be an amount like 12000.00");
              if (cents !== account.original_amount_cents) void onPatch(id, { original_amount_cents: cents });
            }} />
        </label>
        <label>
          Start date
          <input type="date" defaultValue={account.opened_on ?? ""}
            onBlur={(e) => e.target.value !== (account.opened_on ?? "") && void onPatch(id, { opened_on: e.target.value || null })} />
        </label>
        <label>
          APR %
          <input className="num" size={7}
            defaultValue={account.interest_rate_bps == null ? "" : formatApr(account.interest_rate_bps)}
            onBlur={(e) => {
              const text = e.target.value.trim();
              const bps = text ? parseApr(text) : null;
              if (text && bps === null) return onError("APR must be a percent like 6.49");
              if (bps !== account.interest_rate_bps) void onPatch(id, { interest_rate_bps: bps });
            }} />
        </label>
        <Link to={`/loans/${id}`}>progress →</Link>
      </div>
      <div className="toolbar">
        <label>
          Payment match key
          <input value={key} size={32} placeholder="text in the checking description"
            onChange={(e) => setKey(e.target.value)}
            onBlur={() => key.trim() !== (account.payment_match_key ?? "") && void onPatch(id, { payment_match_key: key.trim() || null })} />
        </label>
        {preview && (
          <span className="mono muted">
            matches {preview.count} payment{preview.count === 1 ? "" : "s"}
            {preview.samples[0] ? ` · e.g. ${preview.samples[0]}` : ""}
          </span>
        )}
      </div>
      <table className="grid">
        <thead>
          <tr><th>Values as of</th><th className="num">Amount owed USD</th><th>Note</th><th /></tr>
        </thead>
        <tbody>
          {values.map((v) => (
            <tr key={v.as_of}>
              <td className="mono">{v.as_of}</td>
              <td className="num">{formatCents(-v.value_cents, { plus: false })}</td>
              <td>{v.note}</td>
              <td><button aria-label={`Delete value ${v.as_of}`} onClick={() => void removeValue(v.as_of)}>Delete</button></td>
            </tr>
          ))}
          <tr>
            <td><input type="date" value={draft.as_of} onChange={(e) => setDraft({ ...draft, as_of: e.target.value })} /></td>
            <td className="num">
              <input className="num" size={12} placeholder="owed" value={draft.owed}
                onChange={(e) => setDraft({ ...draft, owed: e.target.value })} />
            </td>
            <td><input value={draft.note} onChange={(e) => setDraft({ ...draft, note: e.target.value })} /></td>
            <td><button disabled={!draft.owed || !draft.as_of} onClick={() => void saveValue()}>Update</button></td>
          </tr>
        </tbody>
      </table>
    </div>
  );
}
