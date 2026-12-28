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
  if (n.startsWith("call") || n === "check") return "var(--act-call)";
  if (n.startsWith("all-in")) return "var(--act-allin)";
  return "var(--act-raise)";
}

// Bet/raise sizes from smallest to largest; all-in has its own darkest colour.
const SHADES: Record<number, string[]> = {
  1: ["#d0584b"],
  2: ["#e8896a", "#b23b3b"],
  3: ["#e8896a", "#d0584b", "#b23b3b"],
};

function isPassive(name: string): boolean {
  const n = name.toLowerCase();
  return n === "fold" || n === "check" || n.startsWith("call");
}

/** Colours for an action list: passive actions as usual, bets/raises in darker reds by size. */
export function actionColors(actions: string[]): string[] {
  const sized = actions.filter((a) => !isPassive(a) && !a.toLowerCase().startsWith("all-in"));
  const shades = SHADES[Math.min(sized.length, 3)] ?? [];
  return actions.map((a) => {
    if (isPassive(a) || a.toLowerCase().startsWith("all-in")) return actionColor(a);
    return shades[Math.min(sized.indexOf(a), shades.length - 1)];
  });
}

export function RangeGrid({
  actions,
  chart,
  highlight,
  reach,
  colorsOverride,
}: {
  actions: string[];
  chart: Record<string, number[]>;
  highlight?: string;
  /** Share of each class that is in range here (0..1); fades thin classes. */
  reach?: Record<string, number>;
  /** Override the per-action colours. */
  colorsOverride?: string[];
}) {
  const colors = colorsOverride ?? actionColors(actions);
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
                <div className="bands" style={reach ? { opacity: 0.25 + 0.75 * (reach[cls] ?? 0) } : undefined}>
                  {f.map((x, k) =>
                    x > 0 ? <span key={k} style={{ width: `${x * 100}%`, background: colors[k] }} /> : null,
                  )}
                </div>
              )}
              <span className="cls">{cls}</span>
            </div>
          );
        })}
      </div>
      <div className="legend">
        {actions.map((a, k) => (
          <span key={a}>
            <i style={{ background: colors[k] }} /> {a}
          </span>
        ))}
        {reach && <span className="muted">faded = only part of the class is in range</span>}
      </div>
    </div>
  );
}
