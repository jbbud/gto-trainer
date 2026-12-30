import type { OpponentRange } from "../api";
import { RangeGrid } from "./RangeGrid";

const RANGE_COLOR = ["#5b8def"];

/** A range with no actions: a single-colour grid, faded by how much of each class is in. */
export function DensityGrid({ weights, highlight }: { weights: Record<string, number>; highlight?: string }) {
  const chart = Object.fromEntries(Object.keys(weights).map((c) => [c, [1]]));
  return (
    <RangeGrid actions={["In range"]} chart={chart} reach={weights} highlight={highlight} colorsOverride={RANGE_COLOR} />
  );
}

export function GroupShares({ groups, highlight }: { groups: { name: string; share: number }[]; highlight?: string | null }) {
  return (
    <table className="ev-table buckets">
      <tbody>
        {groups.map((g) => (
          <tr key={g.name} className={g.name === highlight ? "chosen" : ""}>
            <td>{g.name}</td>
            <td className="share">{Math.round(g.share * 100)}%</td>
            <td>
              <span className="bar-track">
                <span className="bar-fill" style={{ width: `${g.share * 100}%`, background: RANGE_COLOR[0] }} />
              </span>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** Study mode: the opponent's range at the decision you are facing. */
export function OpponentRangePanel({ range }: { range: OpponentRange }) {
  if (range.street === "preflop" && range.chart) {
    return (
      <section className="opp-range">
        <h3>
          {range.position}'s range here ({Math.round((range.width ?? 0) * 100)}% of all hands)
        </h3>
        <DensityGrid weights={range.chart} />
      </section>
    );
  }
  const opps = range.opponents ?? [
    { position: range.position, chart_reach: range.chart_reach, buckets: range.buckets, comparison: range.comparison },
  ];
  return (
    <section className="opp-range">
      {opps.length > 1 && (
        <p className="help">{opps.length + 1}-way pot: one range per opponent still in, in acting order after you.</p>
      )}
      {opps.map((o) => (
        <div key={o.position}>
          <h3>{o.position}'s range on this board</h3>
          {o.buckets && <GroupShares groups={o.buckets} />}
          {o.comparison && <p className="help">{o.comparison}</p>}
          {o.chart_reach && <DensityGrid weights={o.chart_reach} />}
        </div>
      ))}
    </section>
  );
}
