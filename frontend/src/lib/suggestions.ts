// Rule suggestions (FEAT-0010): display text and the accept/undo calls shared by
// Rules › Suggestions and Review › Groups.
import { api, type RuleSuggestion } from "../api/client";
import { emptyDraft, type RuleDraft } from "./rules";

export const SOURCE_LABEL: Record<RuleSuggestion["source"], string> = {
  history: "your labels",
  prefix: "shared prefix",
  bank: "Chase category",
  starter: "common merchant",
};

export function matchText(s: Pick<RuleSuggestion, "match_op" | "match_value">): string {
  return `${s.match_op === "equals" ? "is" : "starts with"} ${s.match_value}`;
}

/** What the rule sets; a payee that doesn't exist yet is marked "new". */
export function setsText(
  s: Pick<RuleSuggestion, "payee_id" | "payee_name" | "category_id">,
  payeeName: (id: number) => string | undefined,
  categoryName: (id: number) => string | undefined,
): string {
  const parts: string[] = [];
  if (s.payee_id != null) parts.push(payeeName(s.payee_id) ?? "?");
  else if (s.payee_name) parts.push(`${s.payee_name} (new)`);
  if (s.category_id != null) parts.push(categoryName(s.category_id) ?? "?");
  return parts.join(" · ");
}

export function acceptBody(s: RuleSuggestion) {
  return {
    match_field: s.match_field,
    match_op: s.match_op,
    match_value: s.match_value,
    payee_id: s.payee_id,
    payee_name: s.payee_id == null ? s.payee_name : null,
    category_id: s.category_id,
  };
}

/** The rule editor, prefilled; a new payee can't be preset, so it names the rule. */
export function draftFromSuggestion(s: RuleSuggestion, payeeName?: string): RuleDraft {
  return {
    ...emptyDraft(),
    name: payeeName ?? s.payee_name ?? s.match_value,
    match_op: s.match_op,
    match_value: s.match_value,
    set_payee_id: s.payee_id ?? null,
    set_category_id: s.category_id ?? null,
  };
}

export interface Accepted {
  rule_id: number;
  created_payee_id: number | null;
  changed: number;
}

export async function acceptSuggestion(s: RuleSuggestion) {
  return api.POST("/api/rules/suggestions/accept", { body: acceptBody(s) });
}

export async function undoAccepted(a: Accepted) {
  return api.POST("/api/rules/suggestions/undo", {
    body: { rule_id: a.rule_id, created_payee_id: a.created_payee_id },
  });
}

export function acceptedText(s: RuleSuggestion, a: Accepted): string {
  return `Rule created: ${matchText(s)} · ${a.changed} row${a.changed === 1 ? "" : "s"} labeled`;
}
