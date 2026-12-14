import { useEffect, useState } from "react";
import { NavLink, Navigate, Route, Routes } from "react-router-dom";
import { api } from "./api/client";
import CommandPalette from "./components/CommandPalette";
import AccountsPage from "./pages/AccountsPage";
import BalancesPage from "./pages/BalancesPage";
import BudgetsPage from "./pages/BudgetsPage";
import DataPage from "./pages/DataPage";
import RecurringPage from "./pages/RecurringPage";
import CashFlowPage from "./pages/CashFlowPage";
import DashboardPage from "./pages/DashboardPage";
import SpendingPage from "./pages/SpendingPage";
import LoanPage from "./pages/LoanPage";
import ImportsPage from "./pages/ImportsPage";
import LabelsPage from "./pages/LabelsPage";
import Placeholder from "./pages/Placeholder";
import RulesPage from "./pages/RulesPage";
import TransfersPage from "./pages/TransfersPage";
import GridTab from "./pages/review/GridTab";
import GroupsTab from "./pages/review/GroupsTab";
import PendingTab from "./pages/review/PendingTab";
import ReviewPage from "./pages/review/ReviewPage";
import { useProgress } from "./lib/review";
import { defaultGroupId, GROUPS_CHANGED } from "./lib/scope";
import { setAccountLabelMode, useAccountLabelMode, type AccountLabelMode } from "./lib/accounts";

function NavItem({ to, label, meta, warn, tone }: { to: string; label: string; meta?: string; warn?: boolean; tone?: "neg" }) {
  return (
    <NavLink to={to} title={label}>
      <span className="label-text">{label}</span>
      {meta && <span className={`meta ${warn ? "warn" : ""} ${tone ?? ""}`}>{meta}</span>}
    </NavLink>
  );
}

/** Unpaired-transfer count for the nav; pages fire "ledger:transfers-changed" after edits. */
function useUnpairedCount(): number | null {
  const [count, setCount] = useState<number | null>(null);
  useEffect(() => {
    const load = () =>
      void api.GET("/api/transfers/summary").then(({ data }) => data && setCount(data.unpaired));
    load();
    window.addEventListener("ledger:transfers-changed", load);
    return () => window.removeEventListener("ledger:transfers-changed", load);
  }, []);
  return count;
}

/** A nav count that reloads on the given events and keeps only the newest response
 * (BUG-0007): budgets and recurring series change with labels and imports too. */
function useNavCount(fetcher: () => Promise<number | undefined>, events: string[]): number {
  const [n, setN] = useState(0);
  useEffect(() => {
    let seq = 0;
    const load = () => {
      const mine = ++seq;
      void fetcher().then((v) => mine === seq && v !== undefined && setN(v));
    };
    load();
    for (const ev of events) window.addEventListener(ev, load);
    return () => {
      seq = -1;
      for (const ev of events) window.removeEventListener(ev, load);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- fixed per call site
  }, []);
  return n;
}

/** Budget lines over budget this month, in the default account group (DESIGN.md §5 nav
 * meta, FEAT-0016). */
const overBudget = async () => {
  const d = new Date();
  const month = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
  const group_id = await defaultGroupId();
  return api.GET("/api/budgets", { params: { query: { month, group_id } } }).then(({ data }) => data?.over_count);
};
/** Late or missed recurring series in the default account group (DESIGN.md §5 nav meta). */
const lateRecurring = async () => {
  const group_id = await defaultGroupId();
  return api.GET("/api/recurring", { params: { query: { group_id } } }).then(({ data }) => data?.late_count);
};

const count = (n: number | null | undefined) => (n ? n.toLocaleString() : undefined);

/** "Show accounts as": a shared setting, the same on every device. */
function AccountLabelPicker() {
  const mode = useAccountLabelMode();
  return (
    <label className="nav-setting">
      Show accounts as
      <select value={mode} onChange={(e) => {
        const m = e.target.value as AccountLabelMode;
        setAccountLabelMode(m);
        void api.PUT("/api/settings/display", { body: { account_label: m } });
      }}>
        <option value="name">Name</option>
        <option value="number">Number</option>
        <option value="both">Name and number</option>
      </select>
    </label>
  );
}

export default function App() {
  const labelMode = useAccountLabelMode();
  useEffect(() => {
    void api.GET("/api/settings/display").then(({ data }) => data?.account_label && setAccountLabelMode(data.account_label));
  }, []);
  const unpaired = useUnpairedCount();
  const progress = useProgress();
  const overBudgetCount = useNavCount(overBudget, ["ledger:budgets-changed", "ledger:labels-changed", GROUPS_CHANGED]);
  const late = useNavCount(lateRecurring, ["ledger:recurring-changed", "ledger:labels-changed", GROUPS_CHANGED]);
  return (
    <div className="shell">
      <nav className="nav">
        <div className="nav-brand">Ledger</div>
        <div className="nav-section">Analytics</div>
        <NavItem to="/dashboard" label="Dashboard" />
        <NavItem to="/spending" label="Spending" />
        <NavItem to="/cash-flow" label="Cash flow" />
        <NavItem to="/balances" label="Balances" />
        <NavItem to="/budgets" label="Budgets" meta={overBudgetCount ? `${overBudgetCount} over` : undefined} tone="neg" />
        <NavItem to="/recurring" label="Recurring" meta={late ? `${late} late` : undefined} warn />
        <div className="nav-section">Data</div>
        <NavItem to="/imports" label="Imports" />
        <div className="nav-section">Review</div>
        <NavItem to="/review/groups" label="Groups" meta={count(progress?.in_groups)} warn={!!progress?.in_groups} />
        <NavItem to="/review/grid" label="Grid" meta={count(progress?.total)} />
        <NavItem to="/review/transfers" label="Transfers" meta={count(unpaired)} warn={!!unpaired} />
        <NavItem to="/rules" label="Rules" />
        <div className="nav-section">Settings</div>
        <NavItem to="/accounts" label="Accounts" />
        <NavItem to="/settings/labels" label="Categories & tags" />
        <NavItem to="/settings/data" label="Data & backups" />
        <AccountLabelPicker />
      </nav>
      <CommandPalette />
      <main className="content" key={labelMode /* labels re-render everywhere */}>
        <Routes>
          <Route path="/" element={<Navigate to="/dashboard" replace />} />
          <Route path="/dashboard" element={<DashboardPage />} />
          <Route path="/spending" element={<SpendingPage />} />
          <Route path="/cash-flow" element={<CashFlowPage />} />
          <Route path="/balances" element={<BalancesPage />} />
          <Route path="/loans/:accountId" element={<LoanPage />} />
          <Route path="/budgets" element={<BudgetsPage />} />
          <Route path="/recurring" element={<RecurringPage />} />
          <Route path="/imports" element={<ImportsPage />} />
          <Route path="/transactions" element={<Navigate to="/review/grid" replace />} />
          <Route path="/review" element={<ReviewPage />}>
            <Route index element={<Navigate to="/review/groups" replace />} />
            <Route path="groups" element={<GroupsTab />} />
            <Route path="grid" element={<GridTab />} />
            <Route path="transfers" element={<TransfersPage />} />
            <Route path="pending" element={<PendingTab />} />
          </Route>
          <Route path="/rules" element={<RulesPage />} />
          <Route path="/accounts" element={<AccountsPage />} />
          <Route path="/settings/labels" element={<LabelsPage />} />
          <Route path="/settings/data" element={<DataPage />} />
          <Route path="*" element={<Placeholder title="Not found" />} />
        </Routes>
      </main>
    </div>
  );
}
