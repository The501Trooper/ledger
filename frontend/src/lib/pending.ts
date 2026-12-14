export type PendingUndo = { ids: number[]; text: string };

export const pendingRows = (n: number) => `${n} pending row${n === 1 ? "" : "s"}`;

/** After a restore, the Undo bar keeps whatever it can still undo: restoring a row from
 * "Recently dismissed" must not throw away Ctrl+Z for an unrelated dismissal (BUG-0014). */
export function undoAfterRestore(undo: PendingUndo | null, restored: number[]): PendingUndo | null {
  if (!undo) return null;
  const left = undo.ids.filter((id) => !restored.includes(id));
  if (left.length === undo.ids.length) return undo;
  return left.length ? { ids: left, text: `Dismissed ${pendingRows(left.length)}` } : null;
}
