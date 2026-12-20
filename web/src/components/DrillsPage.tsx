import { useCallback, useEffect, useRef, useState } from "react";
import { api, type AnswerResult, type DrillCatalog, type Mode, type Question, type StatRow } from "../api";
import { UNIT_SUFFIX, formatDelta, formatMs, formatValue, parseAnswer, toleranceLabel } from "../format";
import { Countdown } from "./Countdown";
import { CardRow } from "./PlayingCard";

const MODE_LABEL: Record<Mode, string> = {
  timed: "Timed",
  estimation: "Estimation",
  untimed: "Untimed",
};

const CARD_LABELS: Record<string, string> = { hero: "You", villain: "Villain", board: "Board" };

export function DrillsPage() {
  const [catalog, setCatalog] = useState<DrillCatalog | null>(null);
  const [drillType, setDrillType] = useState("pot_odds");
  const [mode, setMode] = useState<Mode>("untimed");
  const [tolerance, setTolerance] = useState(5);
  const [pinned, setPinned] = useState<number | null>(null);

  const [question, setQuestion] = useState<Question | null>(null);
  const [startedAt, setStartedAt] = useState(0);
  const [input, setInput] = useState("");
  const [inputError, setInputError] = useState<string | null>(null);
  const [result, setResult] = useState<AnswerResult | null>(null);
  const [elapsed, setElapsed] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [session, setSession] = useState({ n: 0, correct: 0 });
  const [stats, setStats] = useState<StatRow[]>([]);

  const inputRef = useRef<HTMLInputElement>(null);
  const requestId = useRef(0); // ignore responses to superseded question requests
  const nextRef = useRef<HTMLButtonElement>(null);

  const refreshStats = useCallback(() => {
    api.stats().then(setStats).catch(() => {});
  }, []);

  const nextQuestion = useCallback(async () => {
    const id = ++requestId.current;
    setBusy(true);
    setError(null);
    try {
      const q = await api.question(drillType, mode, pinned);
      if (id !== requestId.current) return; // a newer request (drill/mode/level change) won
      setQuestion(q);
      setResult(null);
      setInput("");
      setInputError(null);
      setStartedAt(performance.now());
    } catch (e) {
      if (id === requestId.current) setError(String(e));
    } finally {
      if (id === requestId.current) setBusy(false);
    }
  }, [drillType, mode, pinned]);

  useEffect(() => {
    api.catalog().then((c) => {
      setCatalog(c);
      setTolerance(c.default_tolerance_pct);
    }).catch((e) => setError(String(e)));
    refreshStats();
  }, [refreshStats]);

  // New question whenever the drill, mode, or pinned difficulty changes.
  useEffect(() => {
    void nextQuestion();
  }, [nextQuestion]);

  useEffect(() => {
    if (result) nextRef.current?.focus();
    else if (question) inputRef.current?.focus();
  }, [result, question]);

  const submit = useCallback(
    async (timedOut = false) => {
      if (!question || result || busy) return;
      const value = parseAnswer(input, question.unit);
      if (value === null && !timedOut) {
        setInputError("Enter a number (e.g. 33.3, 1/3, -2.5)");
        return;
      }
      const ms = performance.now() - startedAt;
      setBusy(true);
      try {
        const r = await api.answer(question, mode, tolerance, value, ms);
        setElapsed(ms);
        setResult(r);
        setSession((s) => ({ n: s.n + 1, correct: s.correct + (r.correct ? 1 : 0) }));
        refreshStats();
      } catch (e) {
        setError(String(e));
      } finally {
        setBusy(false);
      }
    },
    [question, result, busy, input, startedAt, mode, tolerance, refreshStats],
  );

  const current = catalog?.drills.find((d) => d.type === drillType);
  const stat = stats.find((s) => s.type === drillType && s.mode === mode);

  return (
    <div className="drills">
      <aside className="sidebar">
        <h2>Drills</h2>
        <ul className="drill-list">
          {catalog?.drills.map((d) => (
            <li key={d.type}>
              <button
                className={d.type === drillType ? "active" : ""}
                onClick={() => setDrillType(d.type)}
                title={d.description}
              >
                {d.name}
              </button>
            </li>
          ))}
        </ul>
      </aside>

      <main className="drill-main">
        <div className="controls">
          <div className="segmented" role="radiogroup" aria-label="Mode">
            {(catalog?.modes ?? ["timed", "estimation", "untimed"]).map((m) => (
              <button
                key={m}
                role="radio"
                aria-checked={m === mode}
                className={m === mode ? "active" : ""}
                onClick={() => setMode(m)}
              >
                {MODE_LABEL[m]}
              </button>
            ))}
          </div>
          {mode === "estimation" && (
            <label className="control">
              Tolerance
              <input
                type="number"
                min={0.5}
                max={50}
                step={0.5}
                value={tolerance}
                onChange={(e) => setTolerance(Math.min(50, Math.max(0.5, Number(e.target.value) || 5)))}
              />
            </label>
          )}
          <label className="control">
            Difficulty
            <select
              value={pinned ?? "adaptive"}
              onChange={(e) => setPinned(e.target.value === "adaptive" ? null : Number(e.target.value))}
            >
              <option value="adaptive">Adaptive</option>
              {[1, 2, 3, 4, 5].map((d) => (
                <option key={d} value={d}>
                  Level {d}
                </option>
              ))}
            </select>
          </label>
        </div>

        {error && <div className="error">{error}</div>}

        {question && (
          <section className="question" aria-live="polite">
            <header className="question-head">
              <span className="drill-name">{current?.name}</span>
              <span className="badge">Level {question.difficulty}</span>
              <span className="badge subtle">{toleranceLabel(question.unit, mode, tolerance)}</span>
              {mode !== "timed" && (
                <span className="badge subtle">target {formatMs(question.target_ms)}</span>
              )}
            </header>

            {current && (
              <p className="when-used">
                <span className="label">When this matters:</span> {current.when_used}
              </p>
            )}

            {question.time_limit_ms !== null && (
              <Countdown
                startedAt={startedAt}
                limitMs={question.time_limit_ms}
                running={!result}
                onExpire={() => void submit(true)}
              />
            )}

            {Object.values(question.cards).some((c) => c.length > 0) && (
              <div className="cards">
                {Object.entries(question.cards).map(([k, cs]) => (
                  <CardRow key={k} label={CARD_LABELS[k] ?? k} cards={cs} />
                ))}
              </div>
            )}

            <p className="prompt">{question.prompt}</p>

            <form
              className="answer-row"
              onSubmit={(e) => {
                e.preventDefault();
                void submit();
              }}
            >
              <input
                ref={inputRef}
                className="answer-input"
                inputMode="decimal"
                autoComplete="off"
                placeholder="Your answer"
                value={input}
                disabled={!!result}
                onChange={(e) => {
                  setInput(e.target.value);
                  setInputError(null);
                }}
                aria-invalid={!!inputError}
                aria-describedby="answer-help"
              />
              {UNIT_SUFFIX[question.unit] && <span className="unit">{UNIT_SUFFIX[question.unit]}</span>}
              {!result && (
                <button type="submit" className="primary" disabled={busy}>
                  Submit
                </button>
              )}
            </form>
            <div id="answer-help" className="help">
              {inputError ?? "Enter submits. Fractions like 1/3 work."}
            </div>

            {result && (
              <div className={`feedback ${result.correct ? "ok" : "bad"}`}>
                <div className="verdict">
                  {result.correct ? "Correct" : result.timed_out ? "Out of time" : "Not quite"}
                  <span className="time">{formatMs(elapsed)}</span>
                </div>
                <dl className="result-grid">
                  <dt>Answer</dt>
                  <dd>{formatValue(result.correct_answer, result.unit, result.decimals)}</dd>
                  {result.error !== null && (
                    <>
                      <dt>Your error</dt>
                      <dd>
                        {formatDelta(result.error, result.unit, result.decimals)} (allowed ±
                        {formatDelta(result.allowed_error, result.unit, result.decimals, false)})
                      </dd>
                    </>
                  )}
                  <dt>Next level</dt>
                  <dd>{result.next_difficulty}</dd>
                </dl>
                <div className="coach">
                  <section>
                    <h3>The math</h3>
                    <p>{result.explanation}</p>
                  </section>
                  <section>
                    <h3>What to notice</h3>
                    <p>{result.notice}</p>
                  </section>
                  <section>
                    <h3>How to use it</h3>
                    <p>{result.takeaway}</p>
                  </section>
                </div>
                <button ref={nextRef} className="primary" onClick={() => void nextQuestion()}>
                  Next question
                </button>
              </div>
            )}
          </section>
        )}

        <footer className="stats">
          <span>
            Session: {session.correct}/{session.n}
          </span>
          {stat && (
            <span>
              {current?.name} · {MODE_LABEL[mode]}: {stat.correct}/{stat.attempts} (
              {Math.round(stat.accuracy * 100)}%), avg {formatMs(stat.avg_time_ms)}, level {stat.difficulty}
            </span>
          )}
        </footer>
      </main>
    </div>
  );
}
