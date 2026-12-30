import { useEffect, useState } from "react";
import { handsApi, type SolveStatus } from "../api";

/** Live progress of the solve a hand is waiting on; calls onDone when it finishes. */
export function SolvingPanel({ initial, onDone }: { initial: SolveStatus; onDone: () => void }) {
  const [st, setSt] = useState(initial);
  useEffect(() => {
    if (initial.status === "done") {
      onDone();
      return;
    }
    return handsApi.watchSolve(initial.key, (s) => {
      setSt(s);
      if (s.status === "done") onDone();
    });
  }, [initial.key, initial.status, onDone]);

  // Exploitability falls roughly geometrically; show progress on a log scale from 100% of pot.
  // Multiway solves have no exploitability measure: they run a fixed number of iterations.
  const e = st.exploitability_pct;
  const total = st.iterations_total ?? null;
  const frac =
    total !== null
      ? Math.min(1, st.iteration / total)
      : e === null
        ? 0
        : Math.min(1, Math.max(0, Math.log(100 / Math.max(e, 1e-6)) / Math.log(100 / st.target_pct)));
  return (
    <div className="solving" role="status" aria-live="polite">
      <div className="solving-head">
        <b>Solving this flop</b> <span className="muted">{st.label}</span>
      </div>
      <div className="countdown">
        <div className="countdown-bar" style={{ width: `${frac * 100}%` }} />
        <span className="countdown-text">
          {st.status === "queued"
            ? "queued behind another solve…"
            : st.status === "error"
              ? `error: ${st.error}`
              : total !== null
                ? `multiway solve: iteration ${st.iteration} of ${total} · ${Math.round(st.seconds)}s`
                : e === null
                  ? "starting…"
                  : `iteration ${st.iteration} · ${e.toFixed(2)}% of pot (target ${st.target_pct}%) · ${Math.round(st.seconds)}s`}
        </span>
      </div>
      <p className="help">
        New flops take a few minutes the first time. Upcoming hands are solved in the background while you play, so
        this is usually skipped.
      </p>
    </div>
  );
}

/** One-line view of the background solver queue. */
export function SolverStatusLine() {
  const [active, setActive] = useState<SolveStatus[] | null>(null);
  useEffect(() => {
    let alive = true;
    const tick = () =>
      handsApi
        .solves()
        .then((r) => alive && setActive(r.enabled ? r.active : null))
        .catch(() => {});
    tick();
    const t = setInterval(tick, 3000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, []);
  if (active === null) return null;
  const running = active.find((s) => s.status === "running");
  const queued = active.filter((s) => s.status === "queued").length;
  return (
    <span className="solver-line" title={running?.label}>
      Solver:{" "}
      {running
        ? running.iterations_total
          ? `pre-solving a multiway flop (${Math.round((100 * running.iteration) / running.iterations_total)}%)`
          : `pre-solving a flop (${running.exploitability_pct?.toFixed(1) ?? "…"}% → ${running.target_pct}%)`
        : "idle"}
      {queued > 0 && `, ${queued} queued`}
    </span>
  );
}
