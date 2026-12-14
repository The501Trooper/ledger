import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, errorText } from "../api/client";
import { GO, chordTarget, isTypingTarget, paletteMatches, type PaletteItem } from "../lib/keys";
import { setThemeChoice } from "../lib/theme";
import Dialog from "./Dialog";
import ShortcutSheet from "./ShortcutSheet";

/** Pages reachable from the palette (DESIGN.md §7); G-keys shown where they exist. */
const PAGES: { path: string; label: string }[] = [
  { path: "/dashboard", label: "Dashboard" },
  { path: "/spending", label: "Spending" },
  { path: "/cash-flow", label: "Cash flow" },
  { path: "/balances", label: "Balances" },
  { path: "/budgets", label: "Budgets" },
  { path: "/recurring", label: "Recurring" },
  { path: "/imports", label: "Imports" },
  { path: "/review/groups", label: "Review › Groups" },
  { path: "/review/grid", label: "Review › Grid" },
  { path: "/review/transfers", label: "Review › Transfers" },
  { path: "/review/pending", label: "Review › Pending" },
  { path: "/rules", label: "Rules" },
  { path: "/rules?view=suggestions", label: "Rules › Suggestions" },
  { path: "/accounts", label: "Accounts" },
  { path: "/settings/labels", label: "Categories & tags" },
  { path: "/settings/data", label: "Data & backups" },
];
const hintFor = (path: string) => {
  const k = Object.entries(GO).find(([, v]) => v.path === path)?.[0];
  return k ? `G ${k.toUpperCase()}` : undefined;
};

/**
 * Global keyboard (DESIGN.md §7, FEAT-0013): ⌘K / Ctrl+K command palette, G-key navigation
 * and the ? shortcut sheet. Single-letter keys never fire while typing in a field.
 */
export default function CommandPalette() {
  const nav = useNavigate();
  const [open, setOpen] = useState(false);
  const [sheet, setSheet] = useState(false);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const [toast, setToast] = useState<string | null>(null);
  const last = useRef<{ key: string; at: number } | null>(null);

  const commands = useMemo<(PaletteItem & { run: () => void | Promise<void> })[]>(() => [
    ...PAGES.map((p) => ({ id: `p:${p.path}`, label: p.label, hint: hintFor(p.path), run: () => nav(p.path) })),
    {
      id: "c:backup", label: "Backup now", run: async () => {
        const { data, error } = await api.POST("/api/backups");
        setToast(error ? errorText(error) : `Backup written · ${data?.name}`);
      },
    },
    { id: "c:export", label: "Export zip (all tables)", run: () => { window.location.href = "/api/export"; } },
    {
      id: "c:redetect", label: "Re-detect recurring charges", run: async () => {
        const { data, error } = await api.POST("/api/recurring/detect");
        if (error) return setToast(errorText(error));
        setToast(`Recurring: ${data?.created} new, ${data?.updated} updated, ${data?.removed} removed`);
        window.dispatchEvent(new Event("ledger:recurring-changed"));
      },
    },
    {
      id: "c:theme", label: "Toggle light / dark theme", run: () => {
        const dark = document.documentElement.dataset.theme !== "light";
        setThemeChoice(dark ? "light" : "dark");
      },
    },
    { id: "c:keys", label: "Keyboard shortcuts", hint: "?", run: () => setSheet(true) },
  ], [nav]);

  const matches = paletteMatches(query, commands) as typeof commands;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        // Not over a page's own dialog (Esc would close both and lose its draft).
        if (!open && document.querySelector('[aria-modal="true"]')) return;
        e.preventDefault();
        last.current = null; // a "g" before the palette must not complete a chord after it
        setOpen((o) => !o);
        setQuery("");
        setActive(0);
        return;
      }
      if (open || sheet) {
        // While the palette or sheet is open, page shortcuts behind it must not fire
        // (Grid E marks reviewed, Recurring Y/N, Groups ↵). Keys inside the dialog pass.
        const inDialog = e.target instanceof Element && e.target.closest('[role="dialog"]');
        if (!inDialog) {
          e.stopImmediatePropagation();
          if (e.key === "Escape") {
            e.preventDefault();
            setOpen(false);
            setSheet(false);
          }
        }
        return;
      }
      if (e.ctrlKey || e.metaKey || e.altKey || isTypingTarget(e.target)) return;
      const now = Date.now();
      const to = chordTarget(last.current, e.key, now);
      if (to) {
        // Capture phase + stop: a page's own single-key handler (the Grid's E = mark
        // reviewed) must not also see the second key of a chord.
        e.preventDefault();
        e.stopImmediatePropagation();
        last.current = null;
        nav(to);
        return;
      }
      if (e.key === "?") {
        e.preventDefault();
        setSheet(true);
      }
      last.current = { key: e.key, at: now };
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [nav, open, sheet]);

  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => setToast(null), 5000);
    return () => clearTimeout(t);
  }, [toast]);

  const run = (i: number) => {
    const c = matches[i];
    if (!c) return;
    setOpen(false);
    void c.run();
  };

  return (
    <>
      {open && (
        <Dialog title="Go to or run…" onClose={() => setOpen(false)}>
          <div className="palette">
            <input autoFocus value={query} placeholder="Type a page or command" aria-label="Command"
              onChange={(e) => { setQuery(e.target.value); setActive(0); }}
              onKeyDown={(e) => {
                if (e.key === "ArrowDown") { e.preventDefault(); setActive((a) => Math.min(a + 1, matches.length - 1)); }
                else if (e.key === "ArrowUp") { e.preventDefault(); setActive((a) => Math.max(a - 1, 0)); }
                else if (e.key === "Enter") { e.preventDefault(); run(active); }
              }} />
            <ul role="listbox">
              {matches.map((c, i) => (
                <li key={c.id} role="option" aria-selected={i === active} className={i === active ? "active" : ""}
                  onMouseEnter={() => setActive(i)} onMouseDown={(e) => { e.preventDefault(); run(i); }}>
                  <span>{c.label}</span>
                  {c.hint && <span className="kbd">{c.hint}</span>}
                </li>
              ))}
              {matches.length === 0 && <li className="muted">No match</li>}
            </ul>
          </div>
        </Dialog>
      )}
      {sheet && <ShortcutSheet onClose={() => setSheet(false)} />}
      {toast && (
        <div className="toast" role="status">
          <span>{toast}</span>
          <button className="chip" onClick={() => setToast(null)} aria-label="Dismiss">×</button>
        </div>
      )}
    </>
  );
}
