import type { ReactNode } from "react";

/** Topbar (title, mono context line, actions) plus padded content. DESIGN.md §4. */
export default function Page({
  title,
  context,
  actions,
  children,
}: {
  title: string;
  context?: ReactNode;
  actions?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <>
      <header className="topbar">
        <h1>{title}</h1>
        {context && <span className="context">{context}</span>}
        {actions && <div className="actions">{actions}</div>}
      </header>
      <div className="page">{children}</div>
    </>
  );
}
