import type { Mode, Unit } from "./api";

export const UNIT_SUFFIX: Record<Unit, string> = {
  pct: "%",
  bb: "bb",
  combos: "combos",
  ratio: "",
};

/** Parse a typed answer. Accepts "33", "33.3", "33%", "-1.5 bb", "1/3" (as a fraction), "  12 ". */
export function parseAnswer(raw: string, unit: Unit): number | null {
  let s = raw.trim().toLowerCase().replace(/,/g, ".");
  s = s.replace(/%$/, "").replace(/bb$/, "").replace(/combos?$/, "").trim();
  if (s === "") return null;
  const frac = /^(-?\d+(?:\.\d+)?)\s*\/\s*(\d+(?:\.\d+)?)$/.exec(s);
  if (frac) {
    const den = Number(frac[2]);
    if (den === 0) return null;
    const v = Number(frac[1]) / den;
    return unit === "pct" ? v * 100 : v;
  }
  if (!/^[-+]?(\d+(\.\d*)?|\.\d+)$/.test(s)) return null;
  return Number(s);
}

export function formatValue(v: number, unit: Unit, decimals: number): string {
  const n = v.toFixed(decimals);
  const sfx = UNIT_SUFFIX[unit];
  if (unit === "pct") return `${n}%`;
  return sfx ? `${n} ${sfx}` : n;
}

/** A difference between two answers. Percent answers differ in percentage points. */
export function formatDelta(v: number, unit: Unit, decimals: number, signed = true): string {
  if (Number(v.toFixed(decimals)) === 0) v = 0; // no "-0.0"
  const sign = signed && v >= 0 ? "+" : "";
  if (unit === "pct") return `${sign}${v.toFixed(decimals)} pts`;
  return sign + formatValue(v, unit, decimals);
}

/** Human description of the tolerance that applies in a mode. */
export function toleranceLabel(unit: Unit, mode: Mode, tolerancePct: number): string {
  if (mode !== "estimation") return "near-exact";
  if (unit === "pct") return `± ${tolerancePct} pts`;
  if (unit === "bb") return `± ${tolerancePct}% of pot`;
  return `± ${tolerancePct}%`;
}

export function formatMs(ms: number): string {
  return `${(ms / 1000).toFixed(1)}s`;
}
