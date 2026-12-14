import { BarChart, LineChart, TreemapChart } from "echarts/charts";
import { AriaComponent, GridComponent, LegendComponent, MarkPointComponent, TooltipComponent } from "echarts/components";
import * as echarts from "echarts/core";
import { SVGRenderer } from "echarts/renderers";
import { useEffect, useRef, useState } from "react";
import { T, registerLedgerThemes, type ThemeTokens } from "../lib/chartTheme";
import { optionKey } from "../lib/charts";

// Only what the pages use, to keep the bundle small. Aria carries the decal (hatch) patterns.
echarts.use([BarChart, LineChart, TreemapChart, GridComponent, TooltipComponent, LegendComponent,
  MarkPointComponent, AriaComponent, SVGRenderer]);
registerLedgerThemes(echarts);

type Theme = "dark" | "light";
const currentTheme = (): Theme => (document.documentElement.dataset.theme === "light" ? "light" : "dark");

/** The active theme, following `<html data-theme>` (DESIGN.md §6: re-init on change). */
export function useChartTheme(): { theme: Theme; tokens: ThemeTokens } {
  const [theme, setTheme] = useState<Theme>(currentTheme);
  useEffect(() => {
    const obs = new MutationObserver(() => setTheme(currentTheme()));
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    return () => obs.disconnect();
  }, []);
  return { theme, tokens: T[theme] };
}

export interface ChartClick {
  seriesId?: string;
  seriesName?: string;
  name?: string;
  dataIndex: number;
  data?: unknown;
}

/**
 * ECharts wrapper: SVG renderer, Ledger theme, resize with the container, re-init when the
 * theme changes (no leaked instances), first-render animation only.
 */
export default function EChart({
  option,
  height = 260,
  onClick,
}: {
  option: echarts.EChartsCoreOption;
  height?: number;
  onClick?: (p: ChartClick) => void;
}) {
  const el = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const clickRef = useRef(onClick);
  const drawn = useRef<string | null>(null); // optionKey of what the chart shows
  const { theme } = useChartTheme();
  useEffect(() => {
    clickRef.current = onClick;
  });

  useEffect(() => {
    if (!el.current) return;
    const c = echarts.init(el.current, `ledger-${theme}`, { renderer: "svg" });
    chart.current = c;
    drawn.current = null;
    c.on("click", (p) => clickRef.current?.(p as unknown as ChartClick));
    const ro = new ResizeObserver(() => c.resize());
    ro.observe(el.current);
    return () => {
      ro.disconnect();
      c.dispose();
      chart.current = null;
    };
  }, [theme]);

  useEffect(() => {
    // Animate the first render only (DESIGN.md §6); updates swap in place.
    const c = chart.current;
    if (!c) return;
    const key = optionKey(option);
    if (key === drawn.current) return; // a new object with the same content: leave it be
    drawn.current = key;
    const first = !c.getOption();
    const wantsAnimation = (option as { animation?: boolean }).animation !== false;
    c.setOption({ ...option, animation: first && wantsAnimation }, { notMerge: true });
  }, [option, theme]);

  return <div ref={el} className="echart" style={{ height, cursor: onClick ? "pointer" : undefined }} />;
}
