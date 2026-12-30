import type { PostflopGrade } from "../api";
import { PlayingCard } from "./PlayingCard";
import { DensityGrid, GroupShares } from "./OpponentRange";
import { RangeGrid, actionColors } from "./RangeGrid";

const LABEL = {
  best: "Best",
  in_mix: "In the mix",
  small: "Small leak",
  mistake: "Mistake",
  blunder: "Blunder",
  off_range: "Not graded",
} as const;

function RangeBuckets({ grade, colors }: { grade: PostflopGrade; colors: string[] }) {
  if (!grade.buckets?.length) return null;
  return (
    <table className="ev-table buckets">
      <thead>
        <tr>
          <th>Hand strength</th>
          <th>Share of range</th>
          <th>How the solver plays it</th>
        </tr>
      </thead>
      <tbody>
        {grade.buckets.map((b) => (
          <tr key={b.name} className={b.name === grade.hero_bucket ? "chosen" : ""}>
            <td>
              {b.name}
              {b.name === grade.hero_bucket ? " (your hand)" : ""}
            </td>
            <td className="share">{Math.round(b.share * 100)}%</td>
            <td>
              <span className="stack-bar" title={grade.actions.map((a, k) => `${a} ${Math.round(b.mix[k] * 100)}%`).join(", ")}>
                {b.mix.map((m, k) =>
                  m > 0.005 ? (
                    <span key={k} style={{ width: `${m * 100}%`, background: colors[k] }}>
                      {m >= 0.15 ? `${Math.round(m * 100)}%` : ""}
                    </span>
                  ) : null,
                )}
              </span>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function PostflopGradeCard({ grade }: { grade: PostflopGrade }) {
  const best = grade.evs_bb ? grade.evs_bb.indexOf(Math.max(...grade.evs_bb)) : -1;
  const colors = actionColors(grade.actions);
  return (
    <article className={`grade pv-${grade.verdict}`}>
      <header>
        <span className="verdict">{LABEL[grade.verdict]}</span>
        {grade.ev_loss_bb !== null && grade.ev_loss_bb > 0.004 && (
          <span className="badge loss">-{grade.ev_loss_bb.toFixed(2)} bb</span>
        )}
        <span className="situation">{grade.situation}</span>
        <span className="hand">
          {grade.hand.map((c) => (
            <PlayingCard key={c} card={c} />
          ))}
          <span className="sep" />
          {grade.board.map((c) => (
            <PlayingCard key={c} card={c} />
          ))}
        </span>
      </header>
      <p className="verdict-text">{grade.verdict_text}</p>
      {grade.freqs && grade.evs_bb && (
        <section>
          <h3>Solver for {grade.hand_class} here</h3>
          <table className="ev-table">
            <thead>
              <tr>
                <th>Action</th>
                <th>Solver plays</th>
                <th>EV</th>
              </tr>
            </thead>
            <tbody>
              {grade.actions.map((a, k) => (
                <tr key={a} className={`${k === grade.chosen ? "chosen" : ""} ${k === best ? "best" : ""}`}>
                  <td>
                    {a}
                    {k === grade.chosen ? " (you)" : ""}
                  </td>
                  <td>
                    <span className="bar-track">
                      <span className="bar-fill" style={{ width: `${grade.freqs![k] * 100}%`, background: colors[k] }} />
                    </span>
                    <span className="bar-val">{Math.round(grade.freqs![k] * 100)}%</span>
                  </td>
                  <td className="ev">{grade.evs_bb![k] >= 0 ? "+" : ""}{grade.evs_bb![k].toFixed(2)} bb</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
      {grade.chart && Object.keys(grade.chart).length > 0 && (
        <details className="range-view">
          <summary>Whole range in this spot</summary>
          <p className="help">
            How the solver plays every hand it can have here. Thinking in ranges means asking what your whole range
            does, not just this hand: which groups bet, which check, and why.
          </p>
          <div className="range-columns">
            <div>
              <h3>Your range: how the solver plays it</h3>
              <RangeBuckets grade={grade} colors={colors} />
              <RangeGrid actions={grade.actions} chart={grade.chart} highlight={grade.hand_class} reach={grade.chart_reach} />
            </div>
            {grade.opponents && grade.opponents.length > 0
              ? grade.opponents.map((o) => (
                  <div key={o.position}>
                    <h3>{o.position}'s range here</h3>
                    <GroupShares groups={o.buckets} />
                    <DensityGrid weights={o.chart_reach} />
                  </div>
                ))
              : grade.opp_buckets &&
                grade.opp_buckets.length > 0 && (
                  <div>
                    <h3>{grade.opp_position}'s range here</h3>
                    <GroupShares groups={grade.opp_buckets} />
                    {grade.opp_chart_reach && <DensityGrid weights={grade.opp_chart_reach} />}
                  </div>
                )}
          </div>
        </details>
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
    </article>
  );
}
