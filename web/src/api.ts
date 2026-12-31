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
    const text = await res.text();
    let detail = text;
    try {
      const d = JSON.parse(text).detail;
      if (typeof d === "string") detail = d;
    } catch {
      /* not JSON */
    }
    throw new Error(detail || `${res.status} ${res.statusText}`);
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

// --- hands (Stage 2 table) ---------------------------------------------------------------

export type Verdict = "best" | "in_mix" | "mistake" | "forced" | "off_chart";

export interface Seat {
  position: string;
  is_hero: boolean;
  stack_bb: number;
  bet_bb: number;
  folded: boolean;
  all_in: boolean;
  cards: string[] | null;
  to_act: boolean;
}

export interface PreflopGrade {
  kind?: "preflop";
  idx?: number;
  flagged?: boolean;
  ev_loss_bb?: null;
  position: string;
  situation: string;
  hand: string[];
  hand_class: string;
  actions: string[];
  freqs: number[] | null;
  chosen: number;
  verdict: Verdict;
  verdict_text: string;
  range_mix: number[];
  notice: string;
  takeaway: string;
  chart: Record<string, number[]>;
  chart_line: string;
  opp_position?: string | null;
  opp_range?: Record<string, number>;
  opp_width?: number | null;
}

export type PostflopVerdict = "best" | "in_mix" | "small" | "mistake" | "blunder" | "off_range";

export interface PostflopGrade {
  kind: "postflop";
  idx: number;
  flagged: boolean;
  street: string;
  position: string;
  situation: string;
  hand: string[];
  hand_class: string;
  board: string[];
  actions: string[];
  freqs: number[] | null;
  evs_bb: number[] | null;
  chosen: number;
  ev_loss_bb: number | null;
  verdict: PostflopVerdict;
  verdict_text: string;
  range_mix: number[];
  equity: number | null;
  notice: string;
  takeaway: string;
  chart?: Record<string, number[]>;
  chart_reach?: Record<string, number>;
  buckets?: { name: string; share: number; mix: number[] }[];
  hero_bucket?: string | null;
  opp_position?: string | null;
  opp_chart_reach?: Record<string, number>;
  opp_buckets?: { name: string; share: number }[];
  /** Multiway: every opponent still in (the last bettor, or else the next to act, first). */
  opponents?: { position: string; chart_reach: Record<string, number>; buckets: { name: string; share: number }[] }[];
}

export interface OpponentRange {
  street: string;
  position: string;
  chart?: Record<string, number>; // preflop: class -> weight
  width?: number;
  chart_reach?: Record<string, number>; // postflop: class -> share in range
  buckets?: { name: string; share: number }[];
  comparison?: string;
  /** Multiway: every opponent still in, in acting order after you. */
  opponents?: {
    position: string;
    chart_reach: Record<string, number>;
    buckets: { name: string; share: number }[];
    comparison: string;
  }[];
}

export type Grade = PreflopGrade | PostflopGrade;

export interface SolveStatus {
  key: string;
  label: string;
  status: "queued" | "running" | "done" | "error";
  iteration: number;
  exploitability_pct: number | null;
  target_pct: number;
  seconds: number;
  error: string | null;
  /** Multiway solves run a fixed number of iterations (no exploitability measure). */
  iterations_total?: number | null;
}

export interface HandResult {
  kind: "flop" | "showdown" | "fold";
  text: string;
  hero_folded: boolean;
  hero_net_bb?: number;
  flop_equity?: number;
  allin_equity?: number;
  villain?: string;
}

export interface HandView {
  id: number;
  code: string;
  seed: string;
  settings_found: boolean;
  hero: string;
  status: "your_turn" | "finished" | "solving";
  street: string;
  pot_bb: number;
  board: string[];
  seats: Seat[];
  legal: { index: number; text: string; type: string }[];
  log: { street: string; position: string; text: string; is_hero: boolean }[];
  decisions: number;
  grades: Grade[];
  ev_loss_bb: number;
  result: HandResult | null;
  solve: SolveStatus | null;
  attribution: string | null;
}

export const handsApi = {
  flag: (handId: number, idx: number, flagged: boolean) =>
    call<{ flagged: boolean }>(`/api/hands/${handId}/decisions/${idx}/flag`, {
      method: "POST",
      body: JSON.stringify({ flagged }),
    }),
  solves: () => call<{ enabled: boolean; active: SolveStatus[] }>("/api/solves"),
  /** Subscribe to a solve's progress (server-sent events). Returns an unsubscribe function. */
  watchSolve: (key: string, onUpdate: (s: SolveStatus) => void) => {
    const es = new EventSource(`/api/solves/${key}/events`);
    es.onmessage = (e) => {
      const st = JSON.parse(e.data) as SolveStatus;
      onUpdate(st);
      if (st.status === "done" || st.status === "error") es.close();
    };
    es.onerror = () => es.close();
    return () => es.close();
  },
  create: (code?: string, seat?: string, line?: string) =>
    call<HandView>("/api/hands", {
      method: "POST",
      body: JSON.stringify(code ? { code } : { seat: seat || null, line: line || null }),
    }),
  opponentRange: (handId: number) => call<{ range: OpponentRange | null }>(`/api/hands/${handId}/opponent-range`),
  get: (id: number) => call<HandView>(`/api/hands/${id}`),
  act: (view: HandView, index: number, acceptThresholdPct: number) =>
    call<HandView>(`/api/hands/${view.id}/act`, {
      method: "POST",
      body: JSON.stringify({
        index,
        decision: view.decisions,
        accept_threshold_pct: acceptThresholdPct,
      }),
    }),
};

// --- training (Stage 6 drills) -------------------------------------------------------------

export type TrainKind = "preflop" | "postflop" | "flagged" | "review";

export interface TrainQuestion {
  kind: TrainKind;
  token: string;
  street: string;
  position: string;
  hand: string[];
  board: string[];
  pot_bb: number;
  to_call_bb: number;
  stack_bb: number;
  log: { street: string; position: string; text: string; is_hero: boolean }[];
  legal: { index: number; text: string; type: string }[];
}

export type TrainGrade = Grade & { correct: boolean; best_index: number | null; train_kind: TrainKind };

export interface FlaggedItem {
  decision_id: number;
  hand_id: number;
  idx: number;
  street: string;
  situation: string | null;
  hand: string[] | null;
  verdict: string | null;
  ev_loss_bb: number | null;
  when: string;
}

export interface TrainStat {
  kind: TrainKind;
  attempts: number;
  correct: number;
  accuracy: number;
  avg_ev_loss_bb: number | null;
}

function qs(params: Record<string, string | undefined>): string {
  const p = Object.entries(params).filter(([, v]) => v);
  return p.length ? "?" + new URLSearchParams(p as [string, string][]).toString() : "";
}

export const trainApi = {
  preflop: (position?: string, situation?: string) =>
    call<TrainQuestion>(`/api/train/preflop/question${qs({ position, situation })}`),
  postflop: (matchup?: string) => call<TrainQuestion>(`/api/train/postflop/question${qs({ matchup })}`),
  matchups: () =>
    call<{ enabled: boolean; matchups: { matchup: string; spots: number }[]; solving: number }>(
      "/api/train/postflop/matchups",
    ),
  prepare: (count: number, matchup?: string) =>
    call<{ queued: number; minutes_estimate: number }>("/api/train/postflop/prepare", {
      method: "POST",
      body: JSON.stringify({ count, matchup: matchup || null }),
    }),
  flagged: () => call<FlaggedItem[]>("/api/train/flagged"),
  flaggedQuestion: (decisionId: number) => call<TrainQuestion>(`/api/train/flagged/${decisionId}/question`),
  answer: (token: string, index: number, timeMs: number) =>
    call<TrainGrade>("/api/train/answer", {
      method: "POST",
      body: JSON.stringify({ token, index, time_ms: Math.round(timeMs) }),
    }),
  stats: () => call<TrainStat[]>("/api/train/stats"),
  opponentRange: (token: string) =>
    call<{ range: OpponentRange | null }>(`/api/train/opponent-range?token=${encodeURIComponent(token)}`),
};

// --- spaced repetition -----------------------------------------------------------------------

export interface ReviewStats {
  due_now: number;
  due_today: number;
  total: number;
  mastered: number;
  next_due_at: string | null;
}

export interface ReviewItem {
  id: number;
  reason: "mistake" | "flagged";
  first_seen: string;
  reps: number;
  lapses: number;
  interval_days: number;
  last_result: string | null;
}

export type ReviewGrade = TrainGrade & {
  schedule: { due_at: string; interval_days: number; mastered: boolean };
  stats: ReviewStats;
  /** What the grade said the first time (sent only after answering: it reveals the answer). */
  first_note: string | null;
};

export const reviewApi = {
  stats: () => call<ReviewStats>("/api/review/stats"),
  next: () => call<{ item: ReviewItem | null; question: TrainQuestion | null; stats: ReviewStats }>("/api/review/next"),
  answer: (id: number, token: string, index: number, timeMs: number) =>
    call<ReviewGrade>(`/api/review/${id}/answer`, {
      method: "POST",
      body: JSON.stringify({ token, index, time_ms: Math.round(timeMs) }),
    }),
};

// --- history & leak report ---------------------------------------------------------------

export interface HistoryItem {
  id: number;
  code: string;
  started_at: string;
  finished_at: string | null;
  status: string;
  hero?: string;
  hero_cards?: string[] | null;
  board?: string[];
  result_text?: string | null;
  net_bb?: number | null;
  ev_loss_bb?: number;
  decisions?: number;
  mistakes?: number;
  flagged?: number;
  postflop?: boolean;
}

export interface LeakRow {
  kind: "preflop" | "postflop";
  category: string;
  drill: Record<string, string>;
  n: number;
  accuracy: number | null;
  mistakes: number;
  ev_loss_bb: number;
  avg_ev_loss_bb: number | null;
  tendencies: { text: string; count: number }[];
  enough_data: boolean;
}

export interface LeakReport {
  source: string;
  summary: {
    preflop_decisions: number;
    preflop_accuracy: number | null;
    postflop_decisions: number;
    postflop_accuracy: number | null;
    postflop_ev_loss_bb: number;
    postflop_avg_ev_loss_bb: number | null;
    ungraded: number;
  };
  top_leaks: LeakRow[];
  preflop: LeakRow[];
  postflop: LeakRow[];
  min_sample: number;
}

export const historyApi = {
  hands: (limit: number, offset: number) =>
    call<{ total: number; items: HistoryItem[] }>(`/api/history/hands?limit=${limit}&offset=${offset}`),
  leaks: (source: string, days?: number) =>
    call<LeakReport>(`/api/history/leaks${qs({ source, days: days ? String(days) : undefined })}`),
};

/** Parameters after '?' in the location hash, e.g. #train?tab=preflop&position=BB. */
export function hashParams(): URLSearchParams {
  const h = window.location.hash;
  const i = h.indexOf("?");
  return new URLSearchParams(i >= 0 ? h.slice(i + 1) : "");
}
