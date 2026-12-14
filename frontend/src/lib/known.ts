import type { ReviewGroup } from "../api/client";

/**
 * Review › Groups "Seen before" step (FEAT-0022): merchants whose reviewed rows all carry
 * one label. Their new rows can get that label from a rule, so future imports sort them.
 */
export function knownGroups(groups: readonly ReviewGroup[]): ReviewGroup[] {
  return groups.filter((g) => g.suggestion?.consistent);
}

/** Unticked at first: a label without a category would leave the rows uncategorised. */
export function initiallySkipped(groups: readonly ReviewGroup[]): Set<string> {
  return new Set(groups.filter((g) => g.suggestion?.category_id == null).map((g) => g.key));
}

/** "Labeled 97 rows and added 48 rules" for the undo bar. */
export function knownDoneText(rules: number, changed: number): string {
  const rows = `${changed.toLocaleString()} row${changed === 1 ? "" : "s"}`;
  return `Labeled ${rows} and added ${rules} rule${rules === 1 ? "" : "s"} for merchants seen before`;
}

/** Why the transfers left in Transfers › Unpaired can't pair, when the cause is known. */
export function beforeHistoryText(
  items: readonly { account_id: number; first_date: string; count: number }[],
  label: (accountId: number) => string,
): string {
  return items
    .map((b) => `${b.count} name ${label(b.account_id)} but are dated before its history starts (${b.first_date})`)
    .join("; ");
}
