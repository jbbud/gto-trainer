import type { PostflopGrade } from "../api";
import { PlayingCard } from "./PlayingCard";
import { actionColor } from "./RangeGrid";

const LABEL = {
  best: "Best",
  in_mix: "In the mix",
  small: "Small leak",
  mistake: "Mistake",
  blunder: "Blunder",
  off_range: "Not graded",
} as const;

function colorFor(name: string): string {
  const n = name.toLowerCase();
  if (n.startsWith("check")) return "var(--act-call)";
  if (n.startsWith("bet")) return "var(--act-raise)";
  return actionColor(name);
}

export function PostflopGradeCard({ grade }: { grade: PostflopGrade }) {
  const best = grade.evs_bb ? grade.evs_bb.indexOf(Math.max(...grade.evs_bb)) : -1;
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
                      <span className="bar-fill" style={{ width: `${grade.freqs![k] * 100}%`, background: colorFor(a) }} />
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
