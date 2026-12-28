import { useCallback, useEffect, useState } from "react";
import {
  handsApi,
  historyApi,
  reviewApi,
  type HandView,
  type HistoryItem,
  type LeakReport,
  type LeakRow,
  type ReviewStats,
} from "../api";
import { DecisionCard } from "./DecisionCard";
import { PlayingCard } from "./PlayingCard";

const PAGE = 25;

function pct(x: number | null | undefined): string {
  return x === null || x === undefined ? "–" : `${Math.round(x * 100)}%`;
}

function drillHref(row: LeakRow): string {
  const p = new URLSearchParams(Object.entries(row.drill).filter(([, v]) => v));
  return `#train?${p.toString()}`;
}

function Cards({ cards }: { cards: string[] | null | undefined }) {
  if (!cards || cards.length === 0) return <span className="muted">–</span>;
  return (
    <span className="mini-cards">
      {cards.map((c) => (
        <PlayingCard key={c} card={c} />
      ))}
    </span>
  );
}

function LeakCard({ row }: { row: LeakRow }) {
  return (
    <article className="leak">
      <header>
        <b>{row.category}</b>
        <span className="badge subtle">{row.n} decisions</span>
      </header>
      <p className="leak-stat">
        {row.kind === "postflop" ? (
          <>
            <span className="loss-num">{row.ev_loss_bb.toFixed(2)} bb</span> lost ({row.avg_ev_loss_bb?.toFixed(2)} bb per
            decision), {row.mistakes} mistakes
          </>
        ) : (
          <>
            <span className="loss-num">{row.mistakes}</span> of {row.n} off the chart ({pct(row.accuracy)} right)
          </>
        )}
      </p>
      {row.tendencies.length > 0 && (
        <ul className="tendencies">
          {row.tendencies.map((t) => (
            <li key={t.text}>
              {t.text} <span className="muted">×{t.count}</span>
            </li>
          ))}
        </ul>
      )}
      <a className="button primary" href={drillHref(row)}>
        Drill this
      </a>
    </article>
  );
}

function LeakTable({ rows, kind, minSample }: { rows: LeakRow[]; kind: "preflop" | "postflop"; minSample: number }) {
  if (rows.length === 0) return <p className="help">No graded {kind} decisions yet.</p>;
  return (
    <table className="ev-table leak-table">
      <thead>
        <tr>
          <th>Spot</th>
          <th>n</th>
          <th>Right</th>
          {kind === "postflop" ? <th>EV lost</th> : <th>Mistakes</th>}
          <th>Most common error</th>
          <th />
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.category} className={r.enough_data ? "" : "thin"} title={r.enough_data ? "" : `Fewer than ${minSample} decisions`}>
            <td>{r.category}</td>
            <td>{r.n}</td>
            <td>{pct(r.accuracy)}</td>
            <td>{kind === "postflop" ? `${r.ev_loss_bb.toFixed(2)} bb` : r.mistakes}</td>
            <td>{r.tendencies[0]?.text ?? ""}</td>
            <td>
              <a href={drillHref(r)}>drill</a>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function HandDetail({ id, onClose }: { id: number; onClose: () => void }) {
  const [v, setV] = useState<HandView | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    handsApi.get(id).then(setV).catch((e) => setError(e instanceof Error ? e.message : String(e)));
  }, [id]);
  if (error) return <div className="error">{error}</div>;
  if (!v) return <p className="help">Loading hand…</p>;
  const hero = v.seats.find((s) => s.is_hero);
  return (
    <section className="hand-detail">
      <header>
        <b>Hand #{v.id}</b> · you were {v.hero} <Cards cards={hero?.cards} /> board <Cards cards={v.board} />
        <button className="secondary" onClick={onClose}>
          Close
        </button>
        {v.status !== "finished" && (
          <a className="button primary" href={`#table?hand=${v.id}`}>
            Continue at the table
          </a>
        )}
      </header>
      <p>{v.result?.text ?? (v.status === "solving" ? "Waiting for a solve." : "Not finished.")}</p>
      <ol className="log inline">
        {v.log.map((l, k) => (
          <li key={k} className={l.is_hero ? "mine" : ""}>
            {l.street !== "preflop" && (k === 0 || v.log[k - 1].street !== l.street) && (
              <span className="street">{l.street}: </span>
            )}
            <span className="pos">{l.position}</span> {l.text}
          </li>
        ))}
      </ol>
      {v.grades.map((g) => (
        <DecisionCard key={`${v.id}-${g.idx}`} handId={v.id} grade={g} />
      ))}
      <p className="help">
        Code <code>{v.code}</code> replays this deal at the table.
      </p>
    </section>
  );
}

export function ReviewPage() {
  const [source, setSource] = useState("all");
  const [days, setDays] = useState<number | undefined>(undefined);
  const [report, setReport] = useState<LeakReport | null>(null);
  const [items, setItems] = useState<HistoryItem[]>([]);
  const [total, setTotal] = useState(0);
  const [open, setOpen] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [rstats, setRstats] = useState<ReviewStats | null>(null);
  useEffect(() => {
    reviewApi.stats().then(setRstats).catch(() => {});
  }, []);

  useEffect(() => {
    historyApi
      .leaks(source, days)
      .then(setReport)
      .catch((e) => setError(String(e)));
  }, [source, days]);

  const loadMore = useCallback((offset: number) => {
    historyApi
      .hands(PAGE, offset)
      .then((r) => {
        setTotal(r.total);
        setItems((prev) => (offset === 0 ? r.items : [...prev, ...r.items]));
      })
      .catch((e) => setError(String(e)));
  }, []);
  useEffect(() => loadMore(0), [loadMore]);

  const s = report?.summary;
  return (
    <main className="review-page">
      {error && <div className="error">{error}</div>}
      <div className="table-toolbar">
        <div className="segmented" role="radiogroup" aria-label="Source">
          {[
            ["all", "Table + drills"],
            ["table", "Table only"],
            ["drills", "Drills only"],
          ].map(([v, l]) => (
            <button key={v} role="radio" aria-checked={source === v} className={source === v ? "active" : ""} onClick={() => setSource(v)}>
              {l}
            </button>
          ))}
        </div>
        <label className="control">
          Period
          <select value={days ?? ""} onChange={(e) => setDays(e.target.value ? Number(e.target.value) : undefined)}>
            <option value="">All time</option>
            <option value="7">Last 7 days</option>
            <option value="30">Last 30 days</option>
          </select>
        </label>
      </div>

      {s && (
        <section className="tiles">
          <div className="tile">
            <span className="tile-num">{pct(s.preflop_accuracy)}</span>
            <span className="tile-label">preflop right ({s.preflop_decisions} decisions)</span>
          </div>
          <div className="tile">
            <span className="tile-num">{pct(s.postflop_accuracy)}</span>
            <span className="tile-label">postflop best or in the mix ({s.postflop_decisions})</span>
          </div>
          {rstats && (
            <a className="tile tile-link" href="#train?tab=review">
              <span className="tile-num">{rstats.due_now}</span>
              <span className="tile-label">
                spots due for review ({rstats.total} queued, {rstats.mastered} mastered) →
              </span>
            </a>
          )}
          <div className="tile">
            <span className="tile-num">{s.postflop_avg_ev_loss_bb === null ? "–" : `${s.postflop_avg_ev_loss_bb.toFixed(2)} bb`}</span>
            <span className="tile-label">EV lost per postflop decision ({s.postflop_ev_loss_bb.toFixed(1)} bb total)</span>
          </div>
        </section>
      )}

      {report && (
        <>
          <section>
            <h2 className="section-title">Biggest leaks</h2>
            {report.top_leaks.length === 0 ? (
              <p className="help">
                Not enough data yet: a spot needs at least {report.min_sample} graded decisions to rank. Keep playing or
                drilling.
              </p>
            ) : (
              <div className="leaks">
                {report.top_leaks.map((r) => (
                  <LeakCard key={r.kind + r.category} row={r} />
                ))}
              </div>
            )}
            <p className="help">
              Single decisions are noisy and grades are only as good as the charts and the solver's bet sizes; trust a
              pattern, not one hand.
            </p>
          </section>
          <section>
            <h2 className="section-title">Postflop by spot</h2>
            <LeakTable rows={report.postflop} kind="postflop" minSample={report.min_sample} />
          </section>
          <section>
            <h2 className="section-title">Preflop by spot</h2>
            <LeakTable rows={report.preflop} kind="preflop" minSample={report.min_sample} />
          </section>
        </>
      )}

      <section>
        <h2 className="section-title">Hand history ({total})</h2>
        {open !== null && <HandDetail id={open} onClose={() => setOpen(null)} />}
        <table className="ev-table history-table">
          <thead>
            <tr>
              <th>#</th>
              <th>When</th>
              <th>Seat</th>
              <th>Hand</th>
              <th>Board</th>
              <th>Result</th>
              <th>EV lost</th>
              <th>Mistakes</th>
            </tr>
          </thead>
          <tbody>
            {items.map((h) => (
              <tr key={h.id} className={`clickable ${open === h.id ? "open" : ""}`} onClick={() => setOpen(h.id)}>
                <td>{h.id}</td>
                <td>{new Date(h.started_at.endsWith("Z") ? h.started_at : h.started_at + "Z").toLocaleString()}</td>
                <td>{h.hero ?? "–"}</td>
                <td>
                  <Cards cards={h.hero_cards} />
                </td>
                <td>
                  <Cards cards={h.board} />
                </td>
                <td>
                  {h.status === "finished"
                    ? h.net_bb !== null && h.net_bb !== undefined
                      ? `${h.net_bb >= 0 ? "+" : ""}${h.net_bb} bb`
                      : "–"
                    : h.status === "unavailable"
                      ? "unavailable"
                      : "unfinished"}
                </td>
                <td>{h.ev_loss_bb ? `${h.ev_loss_bb.toFixed(2)} bb` : "–"}</td>
                <td>
                  {h.mistakes ?? 0}
                  {h.flagged ? " ⚑" : ""}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {items.length < total && (
          <button className="secondary" onClick={() => loadMore(items.length)}>
            Load more
          </button>
        )}
      </section>
    </main>
  );
}
