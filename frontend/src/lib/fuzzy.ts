// Combobox matching per DESIGN.md §5: prefix match on both levels ("Food › Groceries"),
// ranked by usage, with the matched part reported so it can be shown in bold.

export interface Option {
  id: number;
  label: string;
  /** Category group; omitted for payees and tags. */
  group?: string;
  usage?: number;
}

export type Range = [number, number];

export interface Ranked {
  option: Option;
  /** [start, end) ranges in displayText(option) to show in bold. */
  ranges: Range[];
}

/** "Food › Groceries"; a category whose group has the same name shows once. */
export function displayText(o: Option): string {
  return o.group && o.group !== o.label ? `${o.group} › ${o.label}` : o.label;
}

function wordStarts(text: string): number[] {
  const starts: number[] = [];
  for (let i = 0; i < text.length; i++) {
    const isWordChar = /[\p{L}\p{N}]/u.test(text[i]);
    const prevIsWordChar = i > 0 && /[\p{L}\p{N}]/u.test(text[i - 1]);
    if (isWordChar && !prevIsWordChar) starts.push(i);
  }
  return starts;
}

/** Score 0 = whole-text prefix, 1 = word prefix(es), 2 = infix (queries of 2+ chars). */
function match(text: string, query: string): { score: number; ranges: Range[] } | null {
  const hay = text.toLowerCase();
  const q = query.trim().toLowerCase();
  if (hay.startsWith(q)) return { score: 0, ranges: [[0, q.length]] };
  const tokens = q.split(/\s+/);
  const starts = wordStarts(text);
  const ranges: Range[] = [];
  let from = 0;
  for (const tok of tokens) {
    const at = starts.find((s) => s >= from && hay.startsWith(tok, s));
    if (at === undefined) {
      ranges.length = 0;
      break;
    }
    ranges.push([at, at + tok.length]);
    from = at + tok.length;
  }
  if (ranges.length) return { score: 1, ranges };
  if (q.length >= 2) {
    const i = hay.indexOf(q);
    if (i >= 0) return { score: 2, ranges: [[i, i + q.length]] };
  }
  return null;
}

export function rankOptions(query: string, options: Option[], limit = 50): Ranked[] {
  const scored = options.flatMap((option) => {
    if (!query.trim()) return [{ option, ranges: [] as Range[], score: 0 }];
    const m = match(displayText(option), query);
    return m ? [{ option, ranges: m.ranges, score: m.score }] : [];
  });
  scored.sort(
    (a, b) =>
      a.score - b.score ||
      (b.option.usage ?? 0) - (a.option.usage ?? 0) ||
      displayText(a.option).localeCompare(displayText(b.option)),
  );
  return scored.slice(0, limit).map(({ option, ranges }) => ({ option, ranges }));
}

export function splitByRanges(text: string, ranges: Range[]): { text: string; bold: boolean }[] {
  const parts: { text: string; bold: boolean }[] = [];
  let at = 0;
  for (const [s, e] of [...ranges].sort((a, b) => a[0] - b[0])) {
    if (s > at) parts.push({ text: text.slice(at, s), bold: false });
    if (e > s) parts.push({ text: text.slice(s, e), bold: true });
    at = Math.max(at, e);
  }
  if (at < text.length) parts.push({ text: text.slice(at), bold: false });
  return parts;
}
