export type ThemeChoice = "system" | "dark" | "light";
const KEY = "ledger.theme";

export function getThemeChoice(): ThemeChoice {
  try {
    const v = localStorage.getItem(KEY);
    if (v === "dark" || v === "light") return v;
  } catch {
    // storage unavailable: follow the system
  }
  return "system";
}

/** Set <html data-theme>. "system" follows prefers-color-scheme (DESIGN.md §2). */
export function applyTheme(choice: ThemeChoice = getThemeChoice()): void {
  const dark =
    choice === "dark" ||
    (choice === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
}

export function setThemeChoice(choice: ThemeChoice): void {
  try {
    if (choice === "system") localStorage.removeItem(KEY);
    else localStorage.setItem(KEY, choice);
  } catch {
    // storage unavailable: the choice applies to this session only
  }
  applyTheme(choice);
}
