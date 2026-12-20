// Typed client for the FastAPI backend (backend/src/gto/api/app.py).

export type Mode = "timed" | "estimation" | "untimed";
export type Unit = "pct" | "bb" | "combos" | "ratio";

export interface DrillInfo {
  type: string;
  name: string;
  description: string;
  when_used: string;
}

export interface DrillCatalog {
  drills: DrillInfo[];
  modes: Mode[];
  default_tolerance_pct: number;
}

export interface Question {
  type: string;
  difficulty: number;
  seed: string; // decimal string: 64-bit seeds exceed JS number precision
  generator_version: number;
  prompt: string;
  unit: Unit;
  decimals: number;
  facts: [string, string][];
  cards: Record<string, string[]>;
  target_ms: number;
  time_limit_ms: number | null;
}

export interface AnswerResult {
  correct: boolean;
  timed_out: boolean;
  correct_answer: number;
  decimals: number;
  unit: Unit;
  error: number | null;
  allowed_error: number;
  explanation: string;
  notice: string;
  takeaway: string;
  next_difficulty: number;
}

export interface StatRow {
  type: string;
  mode: Mode;
  attempts: number;
  correct: number;
  accuracy: number;
  avg_time_ms: number;
  difficulty: number;
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
  });
  if (!res.ok) {
    throw new Error(`${res.status} ${res.statusText}: ${await res.text()}`);
  }
  return (await res.json()) as T;
}

export const api = {
  catalog: () => call<DrillCatalog>("/api/drills"),
  question: (type: string, mode: Mode, difficulty: number | null) =>
    call<Question>("/api/drills/question", {
      method: "POST",
      body: JSON.stringify({ type, mode, difficulty }),
    }),
  answer: (
    q: Question,
    mode: Mode,
    tolerancePct: number,
    answer: number | null,
    timeMs: number,
  ) =>
    call<AnswerResult>("/api/drills/answer", {
      method: "POST",
      body: JSON.stringify({
        type: q.type,
        difficulty: q.difficulty,
        seed: q.seed,
        mode,
        tolerance_pct: tolerancePct,
        answer,
        time_ms: Math.round(timeMs),
      }),
    }),
  stats: () => call<StatRow[]>("/api/drills/stats"),
};
