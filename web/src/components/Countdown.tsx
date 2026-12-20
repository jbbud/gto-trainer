import { useEffect, useRef, useState } from "react";

/** Shrinking bar for timed mode. Calls onExpire once when the limit passes. */
export function Countdown({
  startedAt,
  limitMs,
  running,
  onExpire,
}: {
  startedAt: number;
  limitMs: number;
  running: boolean;
  onExpire: () => void;
}) {
  const [now, setNow] = useState(() => performance.now());
  const fired = useRef(false);
  const expire = useRef(onExpire);
  expire.current = onExpire;

  useEffect(() => {
    fired.current = false;
  }, [startedAt]);

  useEffect(() => {
    if (!running) return;
    let raf = 0;
    const tick = () => {
      const t = performance.now();
      setNow(t);
      if (t - startedAt >= limitMs) {
        if (!fired.current) {
          fired.current = true;
          expire.current();
        }
        return;
      }
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [running, startedAt, limitMs]);

  const left = Math.max(0, limitMs - (now - startedAt));
  const frac = left / limitMs;
  return (
    <div className="countdown" role="timer" aria-label={`${(left / 1000).toFixed(1)} seconds left`}>
      <div
        className={`countdown-bar ${frac < 0.25 ? "low" : ""}`}
        style={{ width: `${frac * 100}%` }}
      />
      <span className="countdown-text">{(left / 1000).toFixed(1)}s</span>
    </div>
  );
}
