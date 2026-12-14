import { parseDollarsToCents } from "./money";

/** "Amount owed" typed as positive dollars -> the negative cents a liability stores. "1,234.56" -> -123456. */
export function parseOwed(text: string): number | null {
  const cents = parseDollarsToCents(text);
  if (cents === null || cents < 0 || /^\s*[-−]/.test(text)) return null;
  return cents === 0 ? 0 : -cents;
}

/** Basis points as a percent, display only: 649 -> "6.49%". */
export function formatApr(bps: number): string {
  return `${(bps / 100).toFixed(2)}%`;
}

/** "6.49" or "6.49%" -> basis points (649); null if blank or invalid. */
export function parseApr(text: string): number | null {
  const m = /^(\d+)(?:\.(\d{1,2}))?$/.exec(text.trim().replace(/%$/, "").trim());
  if (!m) return null;
  return Number(m[1]) * 100 + Number((m[2] ?? "").padEnd(2, "0"));
}
