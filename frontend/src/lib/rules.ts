// Rule editor model: text fields the form edits, converted to the API body.
import type { components } from "../api/schema";
import { parseDollarsToCents } from "./money";

type RuleOut = components["schemas"]["RuleOut"];
export type RuleBody = Omit<components["schemas"]["RulePreviewIn"], "rule_id" | "priority">;
export type MatchField = "normalized_key" | "raw_description";
export type MatchOp = "contains" | "starts_with" | "equals" | "regex";

export interface RuleDraft {
  name: string;
  enabled: boolean;
  match_field: MatchField;
  match_op: MatchOp;
  match_value: string;
  account_id: number | null;
  bank_type: string;
  /** Signed dollars as typed, e.g. "-50" (spending) or "1000"; blank = no bound. */
  amount_min: string;
  amount_max: string;
  /** Transfer rule (FEAT-0023): money moving from / to these accounts, both sides of a
   * pair; the amounts then bound the transfer's size (positive). */
  transfer_from_account_id: number | null;
  transfer_to_account_id: number | null;
  set_payee_id: number | null;
  set_category_id: number | null;
  add_tag_ids: number[];
}

export function emptyDraft(): RuleDraft {
  return {
    name: "", enabled: true, match_field: "normalized_key", match_op: "starts_with", match_value: "",
    account_id: null, bank_type: "", amount_min: "", amount_max: "",
    transfer_from_account_id: null, transfer_to_account_id: null, set_payee_id: null, set_category_id: null, add_tag_ids: [],
  };
}

const dollars = (c: number | null | undefined) => (c == null ? "" : (c / 100).toFixed(2));

export function draftFromRule(r: RuleOut): RuleDraft {
  return {
    name: r.name, enabled: r.enabled, match_field: r.match_field ?? "normalized_key",
    match_op: r.match_op ?? "starts_with",
    match_value: r.match_value ?? "", account_id: r.account_id ?? null, bank_type: r.bank_type ?? "",
    amount_min: dollars(r.amount_min_cents), amount_max: dollars(r.amount_max_cents),
    transfer_from_account_id: r.transfer_from_account_id ?? null,
    transfer_to_account_id: r.transfer_to_account_id ?? null,
    set_payee_id: r.set_payee_id ?? null, set_category_id: r.set_category_id ?? null,
    add_tag_ids: r.add_tag_ids ?? [],
  };
}

export function ruleBody(d: RuleDraft): { ok: true; body: RuleBody } | { ok: false; error: string } {
  const bound = (text: string, label: string): number | null | string => {
    if (!text.trim()) return null;
    const c = parseDollarsToCents(text);
    return c === null ? `${label} is not a valid amount` : c;
  };
  const min = bound(d.amount_min, "Amount min");
  if (typeof min === "string") return { ok: false, error: min };
  const max = bound(d.amount_max, "Amount max");
  if (typeof max === "string") return { ok: false, error: max };
  return {
    ok: true,
    body: {
      match_field: d.match_field,
      match_op: d.match_op,
      match_value: d.match_value,
      account_id: d.account_id,
      bank_type: d.bank_type.trim() || null,
      amount_min_cents: min,
      amount_max_cents: max,
      transfer_from_account_id: d.transfer_from_account_id,
      transfer_to_account_id: d.transfer_to_account_id,
      set_payee_id: d.set_payee_id,
      set_category_id: d.set_category_id,
      add_tag_ids: d.add_tag_ids,
    },
  };
}

const FIELD: Record<MatchField, string> = { normalized_key: "merchant", raw_description: "description" };
const OP: Record<MatchOp, string> = {
  starts_with: "starts with", contains: "contains", equals: "equals", regex: "matches",
};

/** `merchant starts with "FRESH MART"`, `description matches /^A/`,
 * `transfer Checking → Savings`. `account` names an account id (transfer rules). */
export function describeRule(
  d: {
    match_field?: MatchField;
    match_op?: MatchOp;
    match_value?: string | null;
    transfer_from_account_id?: number | null;
    transfer_to_account_id?: number | null;
  },
  account: (id: number) => string = (id) => `account ${id}`,
): string {
  const value = d.match_value ?? "";
  const op = d.match_op ?? "starts_with";
  const v = op === "regex" ? `/${value}/` : `"${value}"`;
  const text = value.trim() ? `${FIELD[d.match_field ?? "normalized_key"]} ${OP[op]} ${v}` : "";
  const from = d.transfer_from_account_id;
  const to = d.transfer_to_account_id;
  if (from != null || to != null) {
    const ends = `${from != null ? account(from) : "any account"} → ${to != null ? account(to) : "any account"}`;
    return text ? `transfer ${ends} · ${text}` : `transfer ${ends}`;
  }
  return text || "any transaction";
}

/** A transfer rule for one repeating transfer (Review › Transfers, FEAT-0023): both
 * sides of every transfer between the two accounts for exactly that amount. */
export function transferDraft(
  p: { from_account_id?: number | null; to_account_id?: number | null; amount_cents: number },
  account: (id: number) => string,
): RuleDraft {
  const amount = dollars(p.amount_cents);
  const from = p.from_account_id ?? null;
  const to = p.to_account_id ?? null;
  const ends = `${from != null ? account(from) : "any account"} → ${to != null ? account(to) : "any account"}`;
  return {
    ...emptyDraft(),
    name: `${ends} $${amount}`.slice(0, 100),
    match_op: "contains",
    transfer_from_account_id: from,
    transfer_to_account_id: to,
    amount_min: amount,
    amount_max: amount,
  };
}

/** Rules drag reorder: `id` takes `targetId`'s place (above it when moving up, below it
 * when moving down), the way a dragged row lands where it is dropped. */
export function moveId(ids: number[], id: number, targetId: number): number[] {
  const from = ids.indexOf(id);
  const to = ids.indexOf(targetId);
  if (from < 0 || to < 0 || from === to) return [...ids];
  const out = ids.filter((x) => x !== id);
  out.splice(to, 0, id);
  return out;
}
