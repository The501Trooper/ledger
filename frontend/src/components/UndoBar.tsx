import type { ReactNode } from "react";

/** Inline undo callout for the last bulk action (DESIGN.md §1: prefer undo over confirm). */
export default function UndoBar({
  children,
  busy,
  onUndo,
  onDismiss,
  extra,
}: {
  children: ReactNode;
  busy?: boolean;
  onUndo: () => void;
  onDismiss: () => void;
  /** Another action next to Undo, e.g. "Make a rule" after labelling (FEAT-0010). */
  extra?: ReactNode;
}) {
  return (
    <div className="callout" role="status">
      <span>{children}</span>
      <span className="chips">
        {extra}
        <button disabled={busy} onClick={onUndo}>
          Undo <span className="kbd">Ctrl Z</span>
        </button>
        <button className="chip" onClick={onDismiss} aria-label="Dismiss">×</button>
      </span>
    </div>
  );
}
