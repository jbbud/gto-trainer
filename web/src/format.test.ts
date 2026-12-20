import { describe, expect, it } from "vitest";
import { formatDelta, formatValue, parseAnswer, toleranceLabel } from "./format";

describe("parseAnswer", () => {
  it("parses plain numbers and strips units", () => {
    expect(parseAnswer("33.3", "pct")).toBe(33.3);
    expect(parseAnswer(" 33% ", "pct")).toBe(33);
    expect(parseAnswer("-1.5 bb", "bb")).toBe(-1.5);
    expect(parseAnswer("12 combos", "combos")).toBe(12);
    expect(parseAnswer(".5", "ratio")).toBe(0.5);
    expect(parseAnswer("2,5", "ratio")).toBe(2.5);
  });

  it("treats fractions as percentages for pct answers", () => {
    expect(parseAnswer("1/4", "pct")).toBe(25);
    expect(parseAnswer("1/4", "ratio")).toBe(0.25);
    expect(parseAnswer("1/0", "pct")).toBeNull();
  });

  it("rejects junk", () => {
    expect(parseAnswer("", "pct")).toBeNull();
    expect(parseAnswer("abc", "pct")).toBeNull();
    expect(parseAnswer("1.2.3", "pct")).toBeNull();
  });
});

describe("formatting", () => {
  it("formats by unit", () => {
    expect(formatValue(28.571, "pct", 1)).toBe("28.6%");
    expect(formatValue(-3, "bb", 2)).toBe("-3.00 bb");
    expect(formatValue(16, "combos", 0)).toBe("16 combos");
    expect(formatValue(17.727, "ratio", 2)).toBe("17.73");
  });

  it("formats differences in points for percents", () => {
    expect(formatDelta(0, "pct", 1)).toBe("+0.0 pts");
    expect(formatDelta(-0.03, "pct", 1)).toBe("+0.0 pts");
    expect(formatDelta(-2.25, "bb", 2)).toBe("-2.25 bb");
    expect(formatDelta(0.5, "pct", 1, false)).toBe("0.5 pts");
  });

  it("describes tolerance", () => {
    expect(toleranceLabel("pct", "estimation", 5)).toBe("± 5 pts");
    expect(toleranceLabel("bb", "estimation", 5)).toBe("± 5% of pot");
    expect(toleranceLabel("combos", "timed", 5)).toBe("near-exact");
  });
});
