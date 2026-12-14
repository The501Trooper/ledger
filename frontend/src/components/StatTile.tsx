import type { ReactNode } from "react";
import { sparkOption } from "../lib/charts";
import EChart from "./EChart";

/** Stat tile (DESIGN.md §5): caps label, mono value, optional sparkline, delta line. */
export default function StatTile({
  label,
  value,
  valueClass,
  spark,
  sparkColor,
  sparkArea,
  delta,
  onClick,
}: {
  label: string;
  value: string;
  valueClass?: string;
  spark?: number[];
  sparkColor?: string;
  /** Area sparkline (Net worth, DESIGN.md §8). */
  sparkArea?: boolean;
  delta?: ReactNode;
  onClick?: () => void;
}) {
  return (
    <div className={`stat-tile ${onClick ? "clickable" : ""}`} onClick={onClick}>
      <div className="panel-title">{label}</div>
      <div className="stat-row">
        <span className={`stat-value mono ${valueClass ?? ""}`}>{value}</span>
        {spark && spark.length > 1 && sparkColor && (
          <span className="stat-spark"><EChart option={sparkOption(spark, sparkColor, sparkArea)} height={28} /></span>
        )}
      </div>
      {delta && <div className="stat-delta mono">{delta}</div>}
    </div>
  );
}
