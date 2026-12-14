import { Fragment, useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, errorText } from "../api/client";
import type { components } from "../api/schema";
import EChart, { useChartTheme } from "../components/EChart";
import ErrorBox from "../components/ErrorBox";
import Page from "../components/Page";
import { nodeKey, stackedTrendOption, treemapOption } from "../lib/charts";
import { gridUrl, type Drill } from "../lib/drill";
import { GlobalFilterBar, useAccounts, useGlobalFilters } from "../lib/filters";
import { formatCents, magnitudeChange, signClass } from "../lib/money";
import { compareRange, iso, monthsIn, rangeLabel } from "../lib/range";

type Breakdown = components["schemas"]["BreakdownOut"];
type Node = components["schemas"]["NodeOut"];
type Trend = components["schemas"]["TrendPointOut"];

/** Δ% of spending magnitude: +60% = 60% more spent. */
const fmtPct = (p: number | null, cur: number) => (p === null ? (cur ? "new" : "—") : `${p > 0 ? "+" : ""}${p.toFixed(0)}%`);
const pct = (part: number, whole: number) => (whole ? `${((100 * part) / whole).toFixed(1)}%` : "—");

/** Drill filters for a breakdown node, given its ancestors. */
function nodeDrill(path: Node[]): Partial<Drill> {
  const [g, c, leaf] = path;
  const out: Partial<Drill> = {};
  if (g.kind === "moved_out") return c ? { moved_to_account_id: c.id } : { moved: true }; // FEAT-0016
  if (g.kind === "uncategorized") out.uncategorized = true;
  else if (!c) out.category_group_id = g.id;
  if (c && c.kind === "category") out.category_id = c.id;
  const l = leaf ?? (c && c.kind !== "category" ? c : undefined);
  if (l?.kind === "payee") out.payee_id = l.id;
  if (l?.kind === "merchant") {
    out.normalized_key = l.name;
    out.no_payee = true;
  }
  return out;
}

/**
 * Spending (DESIGN.md §8): treemap + expandable group → category → payee table with the
 * previous period, monthly stacked trend by group, top payees, tags. Every figure drills
 * down to the Grid rows behind it; footers reconcile to total spending.
 */
export default function SpendingPage() {
  const f = useGlobalFilters();
  const accounts = useAccounts();
  const nav = useNavigate();
  const { tokens } = useChartTheme();
  const [data, setData] = useState<Breakdown | null>(null);
  const [trend, setTrend] = useState<Trend[]>([]);
  const [open, setOpen] = useState<Set<string>>(new Set());
  const [zoom, setZoom] = useState<string | null>(null); // treemap: a group's nodeKey
  const [error, setError] = useState<string | null>(null);

  // A zoom on a group that the current filters no longer show falls back to all groups.
  const zoomed = (data?.nodes ?? []).find((n) => (n.kind === "group" || n.kind === "moved_out") && n.amount_cents < 0 && nodeKey(n) === zoom) ?? null;
  const { start, end } = f.range;
  const prev = compareRange(f.range, f.compare);
  const sq = f.query; // group_id / account_id (FEAT-0016)
  const ready = f.scope !== null;
  const today = iso(new Date());
  // The trend shows the range when it spans 3+ months, else the 12 months ending with it.
  const trendRange = useMemo(() => {
    const e = end ?? today;
    if (start && monthsIn({ start, end: e }).length >= 3) return { start, end: e };
    const d = new Date(`${e}T00:00:00`);
    return { start: iso(new Date(d.getFullYear(), d.getMonth() - 11, 1)), end: e };
  }, [start, end, today]);

  useEffect(() => {
    if (!ready) return; // the default group decides the scope
    const q = { ...sq, start: start ?? undefined, end: end ?? undefined };
    let live = true; // ignore responses for superseded filters
    void Promise.all([
      api.GET("/api/analytics/spending", {
        params: { query: { ...q, prev_start: prev?.start ?? undefined, prev_end: prev?.end ?? undefined } },
      }),
      api.GET("/api/analytics/trend", { params: { query: { ...sq, ...trendRange } } }),
    ]).then(([s, t]) => {
      if (!live) return;
      if (s.data) setData(s.data);
      if (t.data) setTrend(t.data);
      const err = s.error ?? t.error;
      setError(err ? errorText(err) : null);
    });
    return () => {
      live = false;
    };
  }, [sq, ready, start, end, prev?.start, prev?.end, trendRange]);

  const total = data?.total_cents ?? 0;
  const drill = (extra: Partial<Drill>, r: { start: string | null; end: string | null } = f.range) =>
    nav(gridUrl({ start: r.start, end: r.end, ...sq, from: "spending", kind: "spending", ...extra }));
  const toggle = (k: string) => setOpen((s) => {
    const n = new Set(s);
    if (n.has(k)) n.delete(k);
    else n.add(k);
    return n;
  });
  const trendMonths = monthsIn(trendRange);

  // Month-vs-month: categories (and Uncategorized) by |Δ|.
  const mvm = useMemo(() => {
    const rows: { key: string; name: string; path: Node[]; cur: number; prev: number }[] = [];
    for (const g of data?.nodes ?? []) {
      if (g.kind === "uncategorized") rows.push({ key: "u", name: g.name, path: [g], cur: g.amount_cents, prev: g.prev_cents });
      else if (g.kind === "moved_out") for (const c of g.children ?? []) {
        rows.push({ key: `m${c.id}`, name: `${g.name} › ${c.name}`, path: [g, c], cur: c.amount_cents, prev: c.prev_cents });
      }
      else for (const c of g.children ?? []) {
        rows.push({ key: `c${c.id}`, name: g.name === c.name ? c.name : `${g.name} › ${c.name}`, path: [g, c], cur: c.amount_cents, prev: c.prev_cents });
      }
    }
    return rows.sort((a, b) => Math.abs(b.cur - b.prev) - Math.abs(a.cur - a.prev));
  }, [data]);

  const row = (n: Node, path: Node[], depth: number) => {
    const key = path.map((p) => `${p.kind}:${p.id ?? p.name}`).join("/");
    const kids = n.children ?? [];
    const isOpen = open.has(key);
    const d = n.amount_cents - n.prev_cents;
    return (
      <Fragment key={key}>
        <tr className={`selectable depth-${depth} ${n.kind === "uncategorized" ? "uncat-row" : ""}`}
          onClick={() => drill(nodeDrill(path))}>
          <td style={{ paddingLeft: 12 + depth * 18 }}>
            {kids.length > 0 ? (
              <button className="chip tree-toggle" onClick={(e) => {
                e.stopPropagation();
                toggle(key);
              }} aria-label={isOpen ? "Collapse" : "Expand"}>{isOpen ? "▾" : "▸"}</button>
            ) : <span className="tree-spacer" />}
            <span className={n.kind === "merchant" ? "mono" : n.kind === "uncategorized" ? "uncat" : ""}>{n.name}</span>
          </td>
          <td className={`num mono ${signClass(n.amount_cents)}`}>{formatCents(n.amount_cents)}</td>
          <td className="num mono muted">{pct(n.amount_cents, total)}</td>
          <td className={`num mono ${d ? (d < 0 ? "neg" : "pos") : "muted"}`}>{prev ? formatCents(d) : "—"}</td>
          <td className="num mono muted">{n.count}</td>
        </tr>
        {isOpen && kids.map((c) => row(c, [...path, c], depth + 1))}
      </Fragment>
    );
  };

  return (
    <Page
      title="Spending"
      context={`${rangeLabel(f.range)}${prev ? ` · vs ${rangeLabel(prev)}` : ""} · transfers excluded`}
      actions={<GlobalFilterBar f={f} accounts={accounts} compare />}
    >
      {error && <ErrorBox message={error} />}
      <div className="spend-split">
        <section className="panel">
          <div className="panel-head">
            <span className="panel-title tree-crumbs">
              {zoomed ? <>
                <button className="link" onClick={() => setZoom(null)}>All groups</button>
                {" › "}{zoomed.name}{" · "}
                <button className="link" onClick={() => drill(zoomed.kind === "moved_out" ? { moved: true } : { category_group_id: zoomed.id })}>transactions →</button>
              </> : "Breakdown"}
            </span>
            <span className="mono muted">{zoomed ? `click ${zoomed.kind === "moved_out" ? "an account" : "a category"} → transactions` : "click a group to zoom in"}</span>
          </div>
          {data && data.nodes.length ? (
            <EChart option={treemapOption(data.nodes, tokens, zoomed ? zoom : null)} height={360}
              onClick={(p) => {
                const node = (p.data as { node?: { kind: string; id: number | null } } | undefined)?.node;
                if (!node) return;
                if (node.kind === "uncategorized") drill({ uncategorized: true });
                else if (node.kind === "group" || node.kind === "moved_out") setZoom(nodeKey({ ...node, name: p.name ?? "" }));
                else if (node.kind === "category") drill({ category_id: node.id });
                else if (node.kind === "account") drill({ moved_to_account_id: node.id });
              }} />
          ) : <div className="empty">No spending in this range.</div>}
        </section>
        <section className="panel">
          <div className="panel-head">
            <span className="panel-title">Group › category › payee</span>
            <span className="chips">
              <button className="chip" onClick={() => setOpen(new Set((data?.nodes ?? []).map((g) => `${g.kind}:${g.id ?? g.name}`)))}>Expand</button>
              <button className="chip" onClick={() => setOpen(new Set())}>Collapse</button>
            </span>
          </div>
          <div className="scroll" style={{ maxHeight: 360 }}>
            <table className="grid">
              <thead><tr><th>Name</th><th className="num">This period</th><th className="num">%</th><th className="num">vs prev</th><th className="num">Txns</th></tr></thead>
              <tbody>{(data?.nodes ?? []).map((g) => row(g, [g], 0))}</tbody>
            </table>
          </div>
          <div className="panel-foot mono">
            <span>{data?.count ?? 0} rows = total spending</span>
            <span>
              <span className="neg">{formatCents(total)}</span>
              {prev && <span className="muted"> · prev {formatCents(data?.prev_total_cents ?? 0)}</span>}
            </span>
          </div>
        </section>
      </div>

      <section className="panel">
        <div className="panel-head">
          <span className="panel-title">Monthly by group · {trendMonths.length} months</span>
          <span className="mono muted">click a bar → that group's transactions in that month</span>
        </div>
        <div style={{ padding: "8px 12px" }}>
          <EChart option={stackedTrendOption(trend, trendMonths, tokens, today.slice(0, 7))} height={300}
            onClick={(p) => {
              const month = trendMonths[p.dataIndex];
              // Series are keyed by group id (two groups may share a name).
              const key = (t: Trend) => t.kind === "moved_out" ? "moved_out" : t.group_id == null ? "uncategorized" : `group:${t.group_id}`;
              const point = trend.find((t) => t.month === month && key(t) === p.seriesId);
              if (!month || !point) return;
              const [y, m] = month.split("-").map(Number);
              const r = { start: iso(new Date(y, m - 1, 1)), end: iso(new Date(y, m, 0)) };
              drill(point.kind === "moved_out" ? { moved: true }
                : point.group_id == null ? { uncategorized: true } : { category_group_id: point.group_id }, r);
            }} />
        </div>
      </section>

      <div className="dash-row">
        <section className="panel">
          <div className="panel-head"><span className="panel-title">Top payees</span></div>
          <table className="grid">
            <tbody>
              {(data?.top_payees ?? []).map((p) => (
                <tr key={`${p.kind}-${p.id ?? p.name}`} className="selectable"
                  onClick={() => drill(p.kind === "payee" ? { payee_id: p.id } : p.kind === "moved" ? { moved_to_account_id: p.id } : { normalized_key: p.name, no_payee: true })}>
                  <td className={p.kind === "merchant" ? "mono" : ""}>{p.name}</td>
                  <td className="num mono muted">{p.count}</td>
                  <td className="num mono muted">{pct(p.amount_cents, total)}</td>
                  <td className={`num mono ${signClass(p.amount_cents)}`}>{formatCents(p.amount_cents)}</td>
                </tr>
              ))}
              {data && data.other_count > 0 && (
                <tr><td className="muted">Other</td><td className="num mono muted">{data.other_count}</td>
                  <td className="num mono muted">{pct(data.other_cents, total)}</td>
                  <td className="num mono">{formatCents(data.other_cents)}</td></tr>
              )}
            </tbody>
          </table>
          <div className="panel-foot mono"><span>top {data?.top_payees.length ?? 0} + other</span><span className="neg">{formatCents(total)}</span></div>
        </section>

        <section className="panel">
          <div className="panel-head">
            <span className="panel-title">This period vs {f.compare === "year" ? "a year earlier" : "previous"}</span>
            <span className="mono muted">{prev ? rangeLabel(prev) : "no previous period"}</span>
          </div>
          <div className="scroll" style={{ maxHeight: 420 }}>
            <table className="grid">
              <thead><tr><th>Category</th><th className="num">Now</th><th className="num">Prev</th><th className="num">Δ</th><th className="num">Δ%</th></tr></thead>
              <tbody>
                {mvm.map((r) => {
                  const d = r.cur - r.prev;
                  return (
                    <tr key={r.key} className="selectable" onClick={() => drill(nodeDrill(r.path))}>
                      <td className={r.key === "u" ? "uncat" : ""}>{r.name}</td>
                      <td className="num mono">{formatCents(r.cur)}</td>
                      <td className="num mono muted">{formatCents(r.prev)}</td>
                      <td className={`num mono ${d < 0 ? "neg" : d > 0 ? "pos" : "muted"}`}>{formatCents(d)}</td>
                      <td className="num mono muted">{fmtPct(magnitudeChange(r.cur, r.prev), r.cur)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <div className="panel-foot mono">
            <span>Σ</span>
            <span>{formatCents(total)} vs {formatCents(data?.prev_total_cents ?? 0)}</span>
          </div>
        </section>
      </div>

      {data && data.tags.length > 0 && (
        <section className="panel">
          <div className="panel-head">
            <span className="panel-title">Tags</span>
            <span className="mono muted">a row can carry several tags, so these don't add up to the total</span>
          </div>
          <table className="grid">
            <tbody>
              {data.tags.map((t) => (
                <tr key={t.id} className="selectable" onClick={() => drill({ tag_id: t.id })}>
                  <td><span className="tag">#{t.name}</span></td>
                  <td className="num mono muted">{t.count}</td>
                  <td className="num mono muted">{pct(t.amount_cents, total)}</td>
                  <td className={`num mono ${signClass(t.amount_cents)}`}>{formatCents(t.amount_cents)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
    </Page>
  );
}

