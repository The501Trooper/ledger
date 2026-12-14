import { useEffect, type ReactNode } from "react";

/** Modal dialog (DESIGN.md §5): surface-3, shadow-3, 6px radius, Esc cancels. */
export default function Dialog({
  title,
  onClose,
  children,
  wide,
}: {
  title: ReactNode;
  onClose: () => void;
  children: ReactNode;
  wide?: boolean;
}) {
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="scrim" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className={`dialog ${wide ? "wide" : ""}`} role="dialog" aria-modal="true">
        <div className="panel-head">
          <span className="panel-title">{title}</span>
          <button className="chip" onClick={onClose} aria-label="Close">esc</button>
        </div>
        {children}
      </div>
    </div>
  );
}
