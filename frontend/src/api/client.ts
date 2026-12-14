import createClient from "openapi-fetch";
import type { components, paths } from "./schema";

export const api = createClient<paths>({ baseUrl: "" });

export type Account = components["schemas"]["AccountOut"];
export type AccountKind = Account["kind"];
export type AccountUpdate = components["schemas"]["AccountUpdate"];
export type FilePreview = components["schemas"]["FilePreviewOut"];
export type ImportRecord = components["schemas"]["ImportOut"];
export type CommitResult = components["schemas"]["CommitResultOut"];
export type Transaction = components["schemas"]["TransactionOut"];
export type Coverage = components["schemas"]["CoverageOut"];
export type TransferRecord = components["schemas"]["TransferOut"];
export type TransferMethod = TransferRecord["method"];
export type Unpaired = components["schemas"]["UnpairedOut"];

/** Turn an openapi-fetch error body into a readable message. */
export function errorText(error: unknown): string {
  if (error && typeof error === "object" && "detail" in error) {
    const detail = (error as { detail: unknown }).detail;
    return typeof detail === "string" ? detail : JSON.stringify(detail);
  }
  return String(error);
}

export type Payee = components["schemas"]["PayeeOut"];
export type CategoryGroup = components["schemas"]["CategoryGroupOut"];
export type Category = components["schemas"]["CategoryOut"];
export type Tag = components["schemas"]["TagOut"];
export type Rule = components["schemas"]["RuleOut"];
export type RuleIn = components["schemas"]["RuleIn"];
export type RulePreviewIn = components["schemas"]["RulePreviewIn"];
export type Impact = components["schemas"]["ImpactOut"];
export type ReviewGroup = components["schemas"]["GroupOut"];
export type TransferSummary = components["schemas"]["TransferSummaryOut"];
export type RuleSuggestion = components["schemas"]["RuleSuggestionOut"];
export type BankCategory = components["schemas"]["BankCategoryOut"];
export type Progress = components["schemas"]["ProgressOut"];
export type Snapshot = components["schemas"]["SnapshotModel"];
export type LabelIn = components["schemas"]["LabelIn"];
export type Totals = components["schemas"]["TotalsOut"];
