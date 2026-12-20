// 13x13 hand-class grid (DESIGN.md 10). Each cell is split into bands proportional to the
// action frequencies; classes that cannot reach the spot are blank.

const RANKS = "AKQJT98765432";

export const GRID_CLASSES: string[][] = Array.from({ length: 13 }, (_, i) =>
  Array.from({ length: 13 }, (_, j) => {
    if (i === j) return RANKS[i] + RANKS[j];
    return i < j ? RANKS[i] + RANKS[j] + "s" : RANKS[j] + RANKS[i] + "o";
  }),
);

export function actionColor(name: string): string {
  const n = name.toLowerCase();
  if (n === "fold") return "var(--act-fold)";
  if (n.startsWith("call all-in")) return "var(--act-call)";
  if (n.startsWith("call")) return "var(--act-call)";
  if (n.startsWith("all-in")) return "var(--act-allin)";
  return "var(--act-raise)";
}

export function RangeGrid({
  actions,
  chart,
  highlight,
}: {
  actions: string[];
  chart: Record<string, number[]>;
  highlight?: string;
}) {
  return (
    <div className="range">
      <div className="range-grid" role="img" aria-label="Chart for this spot by hand class">
        {GRID_CLASSES.flat().map((cls) => {
          const f = chart[cls];
          const title = f
            ? `${cls}: ` + actions.map((a, k) => `${a} ${Math.round(f[k] * 100)}%`).filter((_, k) => f[k] > 0).join(", ")
            : `${cls}: never reaches this spot`;
          return (
            <div key={cls} className={`cell ${cls === highlight ? "hl" : ""} ${f ? "" : "empty"}`} title={title}>
              {f && (
                <div className="bands">
                  {f.map((x, k) =>
                    x > 0 ? <span key={k} style={{ width: `${x * 100}%`, background: actionColor(actions[k]) }} /> : null,
                  )}
                </div>
              )}
              <span className="cls">{cls}</span>
            </div>
          );
        })}
      </div>
      <div className="legend">
        {actions.map((a) => (
          <span key={a}>
            <i style={{ background: actionColor(a) }} /> {a}
          </span>
        ))}
      </div>
    </div>
  );
}
