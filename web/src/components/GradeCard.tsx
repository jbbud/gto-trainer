import type { PreflopGrade } from "../api";
import { PlayingCard } from "./PlayingCard";
import { DensityGrid } from "./OpponentRange";
import { RangeGrid, actionColor } from "./RangeGrid";

const VERDICT_LABEL = {
  best: "Matches the chart",
  in_mix: "In the mix",
  mistake: "Mistake",
  forced: "Forced fold",
  off_chart: "Off the chart",
} as const;

function Bars({ names, values, chosen }: { names: string[]; values: number[]; chosen?: number }) {
  return (
    <div className="bars">
      {names.map((n, k) => (
        <div key={n} className={`bar-row ${k === chosen ? "chosen" : ""}`}>
          <span className="bar-label">
            {n}
            {k === chosen ? " (you)" : ""}
          </span>
          <span className="bar-track">
            <span className="bar-fill" style={{ width: `${values[k] * 100}%`, background: actionColor(n) }} />
          </span>
          <span className="bar-val">{Math.round(values[k] * 100)}%</span>
        </div>
      ))}
    </div>
  );
}

export function GradeCard({ grade, showChart = true }: { grade: PreflopGrade; showChart?: boolean }) {
  return (
    <article className={`grade v-${grade.verdict}`}>
      <header>
        <span className="verdict">{VERDICT_LABEL[grade.verdict]}</span>
        <span className="situation">{grade.situation}</span>
        <span className="hand">
          {grade.hand.map((c) => (
            <PlayingCard key={c} card={c} />
          ))}
        </span>
      </header>
      <p className="verdict-text">{grade.verdict_text}</p>
      {grade.freqs && (
        <section>
          <h3>Chart for {grade.hand_class} here</h3>
          <Bars names={grade.actions} values={grade.freqs} chosen={grade.chosen} />
        </section>
      )}
      <div className="coach">
        <section>
          <h3>What to notice</h3>
          <p>{grade.notice}</p>
        </section>
        <section>
          <h3>How to use it</h3>
          <p>{grade.takeaway}</p>
        </section>
      </div>
      {grade.opp_range && Object.keys(grade.opp_range).length > 0 && (
        <details>
          <summary>
            {grade.opp_position}'s range when they raised ({Math.round((grade.opp_width ?? 0) * 100)}% of all hands)
          </summary>
          <DensityGrid weights={grade.opp_range} />
        </details>
      )}
      {showChart && grade.freqs !== null && Object.keys(grade.chart).length > 0 && (
        <details>
          <summary>Whole chart for this spot</summary>
          <RangeGrid actions={grade.actions} chart={grade.chart} highlight={grade.hand_class} />
        </details>
      )}
    </article>
  );
}
