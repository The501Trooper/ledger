import { GO } from "../lib/keys";
import Dialog from "./Dialog";

const GLOBAL: [string, string][] = [
  ["Ctrl K", "Command palette (pages and actions)"],
  ...Object.values(GO).map(({ label }, i): [string, string] => [`G ${Object.keys(GO)[i].toUpperCase()}`, label]),
  ["?", "This sheet"],
];
const GRID: [string, string][] = [
  ["↑ ↓ / J K", "Move between rows"],
  ["⇧ ↑ ↓", "Extend the selection"],
  ["X", "Select or unselect the row"],
  ["Ctrl A", "Select every row matching the filters"],
  ["⇧-click a header", "Add a secondary sort"],
  ["P / C / T", "Edit payee, category or tags"],
  ["N", "Edit the note"],
  ["E", "Mark reviewed"],
  ["/", "Search"],
  ["Esc", "Cancel or clear the selection"],
  ["Ctrl Z", "Undo the last label change"],
];
const OTHER: [string, string][] = [
  ["Groups: J K / ↑ ↓", "Next or previous group"],
  ["Groups: P / C / T", "Payee, category or tags"],
  ["Groups: ↵ / Ctrl ↵", "Label the group / label and save as a rule"],
  ["Groups: Ctrl Z", "Undo the last label"],
  ["Transfers: J K / ↑ ↓", "Next or previous unpaired row"],
  ["Transfers: L / N / X", "Link the top suggestion / not a transfer / mark external"],
  ["Transfers: Ctrl Z", "Undo the last dismiss"],
  ["Pending: Ctrl Z", "Undo the last dismiss"],
  ["Rules: Alt ↑ ↓, or drag", "Move the selected rule"],
  ["Recurring: J K, Y / N", "Select, confirm or dismiss a series"],
  ["Recurring: ↵", "Show the series' charges"],
];

/** The ? sheet (DESIGN.md §7, FEAT-0013). */
export default function ShortcutSheet({ onClose }: { onClose: () => void }) {
  return (
    <Dialog title="Keyboard shortcuts" onClose={onClose} wide>
      <div className="shortcut-sheet">
        {([["Everywhere", GLOBAL], ["Review › Grid", GRID], ["Other pages", OTHER]] as const).map(([title, rows]) => (
          <section key={title}>
            <div className="panel-title">{title}</div>
            <table className="grid">
              <tbody>
                {rows.map(([k, what]) => (
                  <tr key={k}><td style={{ width: 190 }}><span className="kbd">{k}</span></td><td>{what}</td></tr>
                ))}
              </tbody>
            </table>
          </section>
        ))}
      </div>
    </Dialog>
  );
}
