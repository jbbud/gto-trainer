import { useCallback, useEffect, useState } from "react";
import { handsApi, type HandView, type Seat } from "../api";
import { GradeCard } from "./GradeCard";
import { PlayingCard } from "./PlayingCard";

type FeedbackMode = "learning" | "review";

// Seat slots around the table, clockwise from the hero at the bottom (degrees; y grows down).
const SLOT_ANGLES = [90, 150, 210, 270, 330, 30];

function slotStyle(slot: number): React.CSSProperties {
  const a = (SLOT_ANGLES[slot] * Math.PI) / 180;
  return { left: `${50 + 44 * Math.cos(a)}%`, top: `${50 + 40 * Math.sin(a)}%` };
}

function plural(n: number, word: string): string {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

function SeatView({ seat, slot }: { seat: Seat; slot: number }) {
  const cls = ["seat", seat.is_hero ? "hero" : "", seat.folded ? "folded" : "", seat.to_act ? "acting" : ""].join(" ");
  return (
    <div className={cls} style={slotStyle(slot)}>
      <div className="seat-cards">
        {seat.cards
          ? seat.cards.map((c) => <PlayingCard key={c} card={c} />)
          : !seat.folded && (
              <>
                <span className="card back" aria-label="hidden card" />
                <span className="card back" aria-label="hidden card" />
              </>
            )}
      </div>
      <div className="seat-info">
        <span className="pos">
          {seat.position}
          {seat.position === "BTN" && <span className="dealer">D</span>}
          {seat.is_hero && <span className="you">you</span>}
        </span>
        <span className="stack">{seat.all_in ? "all-in" : `${seat.stack_bb} bb`}</span>
      </div>
      {seat.bet_bb > 0 && <div className="bet">{seat.bet_bb} bb</div>}
    </div>
  );
}

export function TablePage({ acceptThreshold }: { acceptThreshold: number }) {
  const [view, setView] = useState<HandView | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [mode, setMode] = useState<FeedbackMode>(
    () => (localStorage.getItem("feedbackMode") as FeedbackMode) || "learning",
  );
  const [codeInput, setCodeInput] = useState("");
  const [session, setSession] = useState({ hands: 0, decisions: 0, mistakes: 0, net: 0 });

  useEffect(() => localStorage.setItem("feedbackMode", mode), [mode]);

  const run = useCallback(async (f: () => Promise<HandView>) => {
    setBusy(true);
    setError(null);
    try {
      const v = await f();
      setView(v);
      return v;
    } catch (e) {
      setError(String(e));
      return null;
    } finally {
      setBusy(false);
    }
  }, []);

  const newHand = useCallback(
    (code?: string) =>
      run(() => handsApi.create(code)).then((v) => {
        if (v && v.status === "finished") countHand(v);
      }),
    [run],
  );

  function countHand(v: HandView) {
    setSession((s) => ({
      hands: s.hands + 1,
      decisions: s.decisions + v.grades.filter((g) => g.verdict !== "forced").length,
      mistakes: s.mistakes + v.grades.filter((g) => g.verdict === "mistake").length,
      net: s.net + (v.result?.hero_net_bb ?? 0),
    }));
  }

  useEffect(() => {
    void newHand();
  }, [newHand]);

  async function act(index: number) {
    if (!view || busy) return;
    const v = await run(() => handsApi.act(view, index, acceptThreshold));
    if (v && v.status === "finished") countHand(v);
  }

  if (!view) {
    return <main className="table-page">{error ? <div className="error">{error}</div> : "Dealing…"}</main>;
  }

  const heroIdx = view.seats.findIndex((s) => s.is_hero);
  const over = view.status === "finished";
  const lastGrade = view.grades[view.grades.length - 1];
  const showGrades = over || mode === "learning";

  return (
    <main className="table-page">
      <div className="table-toolbar">
        <button className="primary" onClick={() => void newHand()} disabled={busy}>
          New hand
        </button>
        <form
          className="code-form"
          onSubmit={(e) => {
            e.preventDefault();
            if (codeInput.trim()) void newHand(codeInput.trim());
          }}
        >
          <input
            value={codeInput}
            onChange={(e) => setCodeInput(e.target.value)}
            placeholder="Hand code to replay"
            aria-label="Hand code to replay"
          />
          <button type="submit" disabled={busy || !codeInput.trim()}>
            Load
          </button>
        </form>
        <div className="segmented" role="radiogroup" aria-label="Feedback">
          {(["learning", "review"] as const).map((m) => (
            <button key={m} role="radio" aria-checked={mode === m} className={mode === m ? "active" : ""} onClick={() => setMode(m)}>
              {m === "learning" ? "Learning (instant)" : "Review (after hand)"}
            </button>
          ))}
        </div>
      </div>

      {error && <div className="error">{error}</div>}
      {!view.settings_found && (
        <div className="error">This code's settings are not in the local database; using defaults (same cards).</div>
      )}

      <div className="table-layout">
        <section className="felt-wrap">
          <div className="felt">
            <div className="center">
              <div className="pot">Pot {view.pot_bb} bb</div>
              <div className="board">
                {view.board.map((c) => (
                  <PlayingCard key={c} card={c} />
                ))}
              </div>
            </div>
            {view.seats.map((s, i) => (
              <SeatView key={s.position} seat={s} slot={(i - heroIdx + 6) % 6} />
            ))}
          </div>

          <div className="actions">
            {over ? (
              <div className="result">
                <p>{view.result?.text}</p>
                <button className="primary" onClick={() => void newHand()} autoFocus>
                  Next hand
                </button>
              </div>
            ) : (
              view.legal.map((a) => (
                <button key={a.index} className={`act act-${a.type}`} onClick={() => void act(a.index)} disabled={busy}>
                  {a.text}
                </button>
              ))
            )}
          </div>

          <div className="hand-meta">
            <span>
              You are <b>{view.hero}</b>
            </span>
            <span>
              Code <code>{view.code}</code>
            </span>
            <span>
              Session: {plural(session.hands, "hand")}, {plural(session.mistakes, "mistake")} in{" "}
              {plural(session.decisions, "decision")},{" "}
              {session.net >= 0 ? "+" : ""}
              {session.net.toFixed(1)} bb
            </span>
          </div>
        </section>

        <aside className="side">
          <h2>Action</h2>
          <ol className="log">
            {view.log.map((l, k) => (
              <li key={k} className={l.is_hero ? "mine" : ""}>
                <span className="pos">{l.position}</span> {l.text}
              </li>
            ))}
          </ol>
        </aside>
      </div>

      {showGrades && view.grades.length > 0 && (
        <section className="grades">
          <h2>{over ? "Your decisions" : "Last decision"}</h2>
          {(over ? view.grades : [lastGrade]).map((g, k) => (
            <GradeCard key={k} grade={g} />
          ))}
        </section>
      )}
      {!over && mode === "review" && view.grades.length > 0 && (
        <p className="help">Review mode: feedback appears when the hand ends.</p>
      )}
    </main>
  );
}
