// Copied from docs/design/ledger-echarts-theme.ts (Claude Design v0.3); keep in sync.
// Ledger ECharts themes (ES module). Generated from docs/design/ledger-echarts-theme.js.
// import * as echarts from 'echarts'; import { registerLedgerThemes } from './ledger-echarts-theme';
// registerLedgerThemes(echarts); echarts.init(el, theme === 'dark' ? 'ledger-dark' : 'ledger-light');
/* eslint-disable @typescript-eslint/no-explicit-any */
type Opts = { cents?: boolean; plus?: boolean; symbol?: boolean };

const MONO = '"IBM Plex Mono", ui-monospace, monospace';
const UI = 'Barlow, system-ui, sans-serif';
export const T = {
  dark: {
    bg: '#171a1d', text: '#e4e7ea', text2: '#a7afb7', text3: '#7f8891', grid: '#22272c', axis: '#363d44',
    tip: '#23282d', tipBorder: '#363d44', accent: '#7ea5cc', pos: '#5fc4a6', neg: '#ee8d6b', warn: '#e3b553', transfer: '#ab9de3',
    uncatFg: '#59616a', uncatBg: '#2c3136',
    chart: ['#6aa8e0', '#e6a23c', '#4cbf9a', '#d9708a', '#b39ae6', '#d8c95a', '#5ec7d9', '#e07a4f', '#8fc06a', '#c58bc0', '#9aa7b4', '#c9a27a'],
  },
  light: {
    bg: '#fbfbfc', text: '#1d1f20', text2: '#4d5257', text3: '#686d73', grid: '#e8e9eb', axis: '#c4c6ca',
    tip: '#ffffff', tipBorder: '#dcdde0', accent: '#416180', pos: '#1d7a60', neg: '#b14d2c', warn: '#8a6410', transfer: '#6656b0',
    uncatFg: '#9aa0a6', uncatBg: '#e6e7e9',
    chart: ['#2f6db0', '#b9730f', '#1d8a68', '#b04461', '#7c5fc4', '#8f8010', '#1f8fa3', '#b84e20', '#5b8a32', '#93508e', '#66717d', '#8d6a45'],
  },
};
const axisLabel = (t: ThemeTokens) => ({ color: t.text3, fontFamily: MONO, fontSize: 11 });
export function build(t: ThemeTokens): Record<string, any> {
  return {
    color: t.chart,
    backgroundColor: 'transparent',
    textStyle: { fontFamily: UI, color: t.text2, fontSize: 12 },
    animationDuration: 260, animationDurationUpdate: 180, animationEasing: 'cubicOut',
    grid: { left: 4, right: 8, top: 20, bottom: 4, containLabel: true },
    categoryAxis: { axisLine: { lineStyle: { color: t.axis } }, axisTick: { show: false }, axisLabel: axisLabel(t), splitLine: { show: false } },
    valueAxis: { axisLine: { show: false }, axisTick: { show: false }, axisLabel: axisLabel(t), splitLine: { lineStyle: { color: t.grid } }, splitNumber: 4 },
    timeAxis: { axisLine: { lineStyle: { color: t.axis } }, axisTick: { show: false }, axisLabel: axisLabel(t), splitLine: { show: false } },
    legend: { textStyle: { color: t.text2, fontSize: 12 }, icon: 'rect', itemWidth: 8, itemHeight: 8, itemGap: 14 },
    tooltip: {
      backgroundColor: t.tip, borderColor: t.tipBorder, borderWidth: 1, padding: [8, 10],
      textStyle: { color: t.text, fontSize: 12, fontFamily: UI },
      extraCssText: 'border-radius:4px;box-shadow:0 8px 24px rgba(0,0,0,.25);',
      axisPointer: { lineStyle: { color: t.axis }, shadowStyle: { color: 'rgba(126,165,204,0.08)' } },
    },
    line: { symbol: 'circle', symbolSize: 4, showSymbol: false, lineStyle: { width: 1.5 }, emphasis: { focus: 'series' } },
    bar: { barMaxWidth: 28, itemStyle: { borderRadius: 0 }, emphasis: { focus: 'series' } },
    treemap: { breadcrumb: { show: false }, itemStyle: { borderColor: t.bg, borderWidth: 1, gapWidth: 1 }, label: { fontFamily: UI, fontSize: 12 } },
    sunburst: { itemStyle: { borderColor: t.bg, borderWidth: 1 } },
  };
}
// Uncategorized is never a palette color: neutral with a diagonal hatch (decal) so it reads in grayscale.
export const uncategorized = (t: ThemeTokens) => ({ color: t.uncatBg, decal: { symbol: 'rect', dashArrayX: [1, 0], dashArrayY: [2, 3], rotation: -Math.PI / 4, color: t.uncatFg } });
// −1,234.56 / +1,234.56 ; compact for axes: 1.2k
export function money(v: number, opts: Opts = {}): string {
  const abs = Math.abs(v).toLocaleString('en-US', { minimumFractionDigits: opts.cents === false ? 0 : 2, maximumFractionDigits: opts.cents === false ? 0 : 2 });
  const sign = v < 0 ? '\u2212' : (opts.plus && v > 0 ? '+' : '');
  return sign + (opts.symbol ? '$' : '') + abs;
}
export const compact = (v: number): string => (Math.abs(v) >= 1000 ? (v < 0 ? '\u2212' : '') + (Math.abs(v) / 1000).toFixed(Math.abs(v) >= 10000 ? 0 : 1) + 'k' : String(v));

export type ThemeTokens = (typeof T)['dark'];
let registered = false;
export function registerLedgerThemes(echarts: { registerTheme: (name: string, theme: object) => void }): void {
  if (registered) return;
  registered = true;
  echarts.registerTheme('ledger-dark', build(T.dark));
  echarts.registerTheme('ledger-light', build(T.light));
}
