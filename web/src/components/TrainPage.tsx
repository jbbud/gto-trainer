import { useCallback, useEffect, useRef, useState } from "react";
import { hashParams, type OpponentRange, type ReviewGrade, type ReviewItem, type ReviewStats, reviewApi, trainApi, type FlaggedItem, type TrainGrade, type TrainKind, type TrainQuestion, type TrainStat } from "../api";
import { GradeCard } from "./GradeCard";
import { OpponentRangePanel } from "./OpponentRange";
import { PlayingCard } from "./PlayingCard";
import { PostflopGradeCard } from "./PostflopGradeCard";
import { SolverStatusLine } from "./SolvingPanel";

const POSITIONS = ["UTG", "HJ", "CO", "BTN", "SB", "BB"];
const SITUATIONS: [string, string][] = [
  ["", "Any situation"],
  ["rfi", "Folded to you (open)"],
  ["vs_open", "Facing an open"],
  ["squeeze", "Facing an open and a call (squeeze)"],
  ["vs_3bet", "Facing a 3-bet or squeeze (you are in)"],
  ["cold_3bet", "Facing an open and a 3-bet (cold)"],
  ["vs_4bet", "Facing a 4-bet or shove"],
];
const TAB_LABEL: Record<TrainKind, string> = {
  preflop: "Preflop quiz",
  postflop: "Postflop spots",
  flagged: "Flagged replay",
  review: "Review queue",
};

function whenText(iso: string | null): string {
  if (!iso) return "";
  const ms = new Date(iso).getTime() - Date.now();
  if (ms <= 60_000) return "in a minute";
  const min = Math.round(ms / 60_000);
  if (min < 90) return `in ${min} minutes`;
  const h = Math.round(min / 60);
  if (h < 36) return `in ${h} hours`;
  return `in ${Math.round(h / 24)} days`;
}

function QuestionCard({
  q,
  grade,
  busy,
  onAnswer,
}: {
  q: TrainQuestion;
  grade: TrainGrade | null;
  busy: boolean;
  onAnswer: (index: number) => void;
}) {
  return (
    <section className="question train-q">
      <header className="question-head">
        <span className="drill-name">
          You are {q.position}, {q.street}
        </span>
        <span className="badge subtle">pot {q.pot_bb} bb</span>
        {q.to_call_bb > 0 && <span className="badge subtle">to call {q.to_call_bb} bb</span>}
        <span className="badge subtle">{q.stack_bb} bb behind</span>
      </header>
      <div className="cards">
        <div className="card-row">
          <span className="card-row-label">You</span>
          <span className="card-row-cards">
            {q.hand.map((c) => (
              <PlayingCard key={c} card={c} />
            ))}
          </span>
        </div>
        {q.board.length > 0 && (
          <div className="card-row">
            <span className="card-row-label">Board</span>
            <span className="card-row-cards">
              {q.board.map((c) => (
                <PlayingCard key={c} card={c} />
              ))}
            </span>
          </div>
        )}
      </div>
      <ol className="log inline">
        {q.log.length === 0 && <li>Folded to you.</li>}
        {q.log.map((l, k) => (
          <li key={k} className={l.is_hero ? "mine" : ""}>
            {l.street !== "preflop" && (k === 0 || q.log[k - 1].street !== l.street) && (
              <span className="street">{l.street}: </span>
            )}
            <span className="pos">{l.position}</span> {l.text}
          </li>
        ))}
      </ol>
      <div className="actions">
        {q.legal.map((a) => (
          <button
            key={a.index}
            className={`act act-${a.type} ${grade && grade.best_index === a.index ? "was-best" : ""} ${grade && grade.chosen === a.index ? "was-chosen" : ""}`}
            onClick={() => onAnswer(a.index)}
            disabled={busy || grade !== null}
          >
            {a.text}
          </button>
        ))}
      </div>
    </section>
  );
}

export function TrainPage() {
  const initial = hashParams(); // e.g. #train?tab=preflop&position=BB&situation=vs_open (from Review)
  const [tab, setTab] = useState<TrainKind>((initial.get("tab") as TrainKind) || "preflop");
  const [position, setPosition] = useState(initial.get("position") ?? "");
  const [situation, setSituation] = useState(initial.get("situation") ?? "");
  const [matchup, setMatchup] = useState(initial.get("matchup") ?? "");
  const [matchups, setMatchups] = useState<{ matchup: string; spots: number }[]>([]);
  const [postflopEnabled, setPostflopEnabled] = useState(true);
  const [flagged, setFlagged] = useState<FlaggedItem[]>([]);
  const [q, setQ] = useState<TrainQuestion | null>(null);
  const [grade, setGrade] = useState<TrainGrade | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [stats, setStats] = useState<TrainStat[]>([]);
  const [rstats, setRstats] = useState<ReviewStats | null>(null);
  const [item, setItem] = useState<ReviewItem | null>(null);
  const [study, setStudy] = useState(() => localStorage.getItem("studyMode") === "1");
  const [oppRange, setOppRange] = useState<OpponentRange | null>(null);
  useEffect(() => localStorage.setItem("studyMode", study ? "1" : "0"), [study]);
  useEffect(() => {
    setOppRange(null);
    if (!study || !q || grade) return;
    trainApi
      .opponentRange(q.token)
      .then((r) => setOppRange(r.range))
      .catch(() => {});
  }, [study, q, grade]);
  const startedAt = useRef(0);
  // Every question request gets an id; a response is ignored unless it is the latest. Without this
  // a slow request from another tab (e.g. a postflop spot) could land after a review question.
  const requestId = useRef(0);
  const nextRef = useRef<HTMLButtonElement>(null);

  const refreshMeta = useCallback(() => {
    trainApi.stats().then(setStats).catch(() => {});
    trainApi
      .matchups()
      .then((m) => {
        setMatchups(m.matchups);
        setPostflopEnabled(m.enabled);
      })
      .catch(() => {});
    trainApi.flagged().then(setFlagged).catch(() => {});
    reviewApi.stats().then(setRstats).catch(() => {});
  }, []);

  const load = useCallback(
    async (f: () => Promise<TrainQuestion>) => {
      const id = ++requestId.current;
      setBusy(true);
      setError(null);
      setGrade(null);
      setItem(null);
      try {
        const nq = await f();
        if (id !== requestId.current) return;
        setQ(nq);
        startedAt.current = performance.now();
      } catch (e) {
        if (id !== requestId.current) return;
        setQ(null);
        setError(e instanceof Error ? e.message : String(e));
      } finally {
        if (id === requestId.current) setBusy(false);
      }
    },
    [],
  );

  const next = useCallback(() => {
    if (tab === "preflop") void load(() => trainApi.preflop(position, situation));
    else if (tab === "postflop") void load(() => trainApi.postflop(matchup));
    else if (tab === "review") {
      const id = ++requestId.current;
      setGrade(null);
      setError(null);
      setQ(null);
      setItem(null);
      setBusy(false);
      reviewApi
        .next()
        .then((r) => {
          if (id !== requestId.current) return;
          setItem(r.item);
          setQ(r.question);
          setRstats(r.stats);
          startedAt.current = performance.now();
        })
        .catch((e) => id === requestId.current && setError(e instanceof Error ? e.message : String(e)));
    } else {
      ++requestId.current;
      setBusy(false);
      setQ(null);
      setGrade(null);
      refreshMeta();
    }
  }, [tab, position, situation, matchup, load, refreshMeta]);

  useEffect(() => {
    refreshMeta();
  }, [refreshMeta]);
  useEffect(() => {
    next();
  }, [next]);
  useEffect(() => {
    if (grade) nextRef.current?.focus();
  }, [grade]);

  async function answer(index: number) {
    if (!q || grade) return;
    setBusy(true);
    try {
      const ms = performance.now() - startedAt.current;
      if (tab === "review" && item) {
        const g: ReviewGrade = await reviewApi.answer(item.id, q.token, index, ms);
        setGrade(g);
        setRstats(g.stats);
        setNote(
          (g.schedule.mastered
            ? "Mastered: this spot comes back only occasionally now."
            : g.correct
              ? `Right. Next review ${whenText(g.schedule.due_at)}.`
              : "Not yet. It comes back in 10 minutes.") +
            (g.first_note && item.reason !== "flagged" ? ` The first time: ${g.first_note}` : ""),
        );
      } else {
        const g = await trainApi.answer(q.token, index, ms);
        setGrade(g);
      }
      refreshMeta();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }

  async function prepare() {
    try {
      const r = await trainApi.prepare(5, matchup);
      setNote(
        r.queued
          ? `Queued ${r.queued} spots (about ${r.minutes_estimate} min of solving in the background).`
          : "No new spots found to queue.",
      );
      refreshMeta();
    } catch (e) {
      setError(String(e));
    }
  }

  const stat = stats.find((s) => s.kind === tab);

  return (
    <main className="train-page">
      <div className="table-toolbar">
        <div className="segmented" role="tablist" aria-label="Drill type">
          {(Object.keys(TAB_LABEL) as TrainKind[]).map((k) => (
            <button key={k} role="tab" aria-selected={tab === k} className={tab === k ? "active" : ""} onClick={() => setTab(k)}>
              {TAB_LABEL[k]}
              {k === "flagged" && flagged.length > 0 ? ` (${flagged.length})` : ""}
              {k === "review" && rstats ? ` (${rstats.due_now} due)` : ""}
            </button>
          ))}
        </div>
        {(tab === "preflop" || tab === "postflop") && (
          <button className="secondary" onClick={next} disabled={busy}>
            New question
          </button>
        )}
        <label className="control check">
          <input type="checkbox" checked={study} onChange={(e) => setStudy(e.target.checked)} />
          Study mode
        </label>
        {tab === "preflop" && (
          <>
            <label className="control">
              Seat
              <select value={position} onChange={(e) => setPosition(e.target.value)}>
                <option value="">Any seat</option>
                {POSITIONS.map((p) => (
                  <option key={p}>{p}</option>
                ))}
              </select>
            </label>
            <label className="control">
              Spot
              <select value={situation} onChange={(e) => setSituation(e.target.value)}>
                {SITUATIONS.map(([v, l]) => (
                  <option key={v} value={v}>
                    {l}
                  </option>
                ))}
              </select>
            </label>
          </>
        )}
        {tab === "postflop" && (
          <>
            <label className="control">
              Matchup
              <select value={matchup} onChange={(e) => setMatchup(e.target.value)}>
                <option value="">Any ({matchups.reduce((a, m) => a + m.spots, 0)} solved spots)</option>
                {matchups.map((m) => (
                  <option key={m.matchup} value={m.matchup}>
                    {m.matchup} ({m.spots})
                  </option>
                ))}
              </select>
            </label>
            <button className="secondary" onClick={() => void prepare()} disabled={!postflopEnabled}>
              Prepare 5 more spots
            </button>
            <SolverStatusLine />
          </>
        )}
      </div>

      {note && (tab === "postflop" || (tab === "review" && grade)) && <p className="help">{note}</p>}
      {tab === "review" && item && !grade && (
        <p className="help review-why">
          {item.reason === "flagged" ? "You flagged this spot." : "You missed this spot before."} Reviewed{" "}
          {item.reps} time{item.reps === 1 ? "" : "s"} in a row correctly{item.lapses ? `, missed ${item.lapses}×` : ""}.
        </p>
      )}
      {tab === "review" && !q && rstats && !error && (
        <section className="empty-review">
          <p>
            <b>Nothing due right now.</b>{" "}
            {rstats.total === 0
              ? "Spots you get wrong at the table or in drills, and anything you flag, will show up here."
              : `${rstats.total} spots in the queue (${rstats.mastered} mastered); the next one is due ${whenText(rstats.next_due_at)}.`}
          </p>
        </section>
      )}
      {error && <div className="error">{error}</div>}

      {tab === "flagged" && !q && (
        <section className="flagged-list">
          {flagged.length === 0 ? (
            <p className="help">No flagged decisions yet. Use “Flag” on any graded decision at the table.</p>
          ) : (
            <table className="ev-table">
              <thead>
                <tr>
                  <th>Spot</th>
                  <th>Hand</th>
                  <th>Was</th>
                  <th>EV lost</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {flagged.map((f) => (
                  <tr key={f.decision_id}>
                    <td>{f.situation}</td>
                    <td>{f.hand?.join(" ")}</td>
                    <td>{f.verdict?.replace("_", " ")}</td>
                    <td>{f.ev_loss_bb === null ? "–" : `${f.ev_loss_bb.toFixed(2)} bb`}</td>
                    <td>
                      <button className="secondary" onClick={() => void load(() => trainApi.flaggedQuestion(f.decision_id))}>
                        Replay
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}

      {q && <QuestionCard q={q} grade={grade} busy={busy} onAnswer={(i) => void answer(i)} />}
      {q && !grade && study && oppRange && <OpponentRangePanel range={oppRange} />}

      {grade && (
        <section className="grades">
          {grade.kind === "postflop" ? <PostflopGradeCard grade={grade} /> : <GradeCard grade={grade} />}
          <button ref={nextRef} className="primary" onClick={next}>
            {tab === "flagged" ? "Back to flagged list" : tab === "review" ? "Next due spot" : "Next question"}
          </button>
        </section>
      )}

      <footer className="stats">
        {stat ? (
          <span>
            {TAB_LABEL[tab]}: {stat.correct}/{stat.attempts} ({Math.round(stat.accuracy * 100)}%) best or in the mix
            {stat.avg_ev_loss_bb !== null && `, avg EV lost ${stat.avg_ev_loss_bb.toFixed(2)} bb`}
          </span>
        ) : (
          <span>No attempts yet.</span>
        )}
      </footer>
    </main>
  );
}
