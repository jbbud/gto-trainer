# Progress

## Done — Stage 0 (engine foundation)
- **Scaffolding**: `backend/` Python 3.12 package `gto` (uv, pytest, hypothesis, ruff, mypy strict).
- **Seeded RNG** (`gto.rng`): BLAKE2b `derive(seed, domain, *path)` + local counter-mode `HashRng`; bot draws keyed by (street, position, nth decision, salt). Golden tests pin it.
- **Settings** (`gto.settings`): hashed, float-free `ScenarioSettings`; unhashed `UserPrefs`; later-stage knobs present but rejected unless neutral.
- **Hand codes** (`gto.handcode`): 31 Crockford base32 chars; settings resolved by hash, default fallback keeps the same cards.
- **Engine** (`gto.engine`): pure 6-max NLHE with menu-restricted betting, side pots, showdown; versioned JSON verified by replay.

## Done — Stage 1 (math drills)
- **Database** (`gto.db`): numbered SQL migrations via `PRAGMA user_version`. `0001` creates every DESIGN.md §11 table plus `settings(hash, json)`. Seeds are TEXT (unsigned 64-bit).
- **Equity** (`gto.evaluator.equity_vs_hand`): exact enumeration. Preflop takes ~3 s, so 36 classic matchups are precomputed by `backend/scripts/build_preflop_matchups.py` into `drills/data/preflop_matchups.json`.
- **Drills** (`gto.drills`): 8 generators, each a pure function of (type, difficulty 1–5, seed, generator version):
  - pot odds (including facing a raise)
  - MDF / alpha
  - outs to equity (rule of 2/4 shown vs exact)
  - hand vs hand (preflop table, flop, turn)
  - combo counting with blockers
  - EV of a call or a pure bluff
  - bluff share / bluff combos
  - SPR after a preflop line
- **Grading and adaptivity** (`gto.drills.grading`):
  - timed (near-exact within the target time), untimed (near-exact), estimation (tolerance).
  - Difficulty adapts per (type, mode) on the latest run at the current level. It promotes at ≥5 attempts with ≥80% correct and a median time within target, and demotes at ≥4 attempts below 50%.
- **API** (`gto.api.app`): stateless questions (the client never sees the answer before submitting), attempt logging, stats. It serves `web/dist` at `/`.
- **Web UI** (`web/`, Vite + React 19 + TS): drills page with drill list, mode switch, tolerance, adaptive or pinned level, four-color cards, countdown, feedback with explanation, session and lifetime stats.
- **Tests**: 93 backend (generator answers cross-checked by brute force or recomputed from the displayed numbers; API flows) + 6 web unit tests. The UI was driven end to end in headless Chromium (answer, invalid input, timed expiry, estimation mode).

## Done — Drill coaching (after Stage 1 feedback)
- Every drill question now explains **what to notice** in that exact spot (bet-size anchors, sunk chips when raised, who leads and how many cards flip it, chops, which cards block which combos, the SPR bucket) and **how to use it** (which decision the number feeds and what to compare it with). Each drill also says **when it matters** before you answer. Answers are unchanged for every seed.

## Done — Stage 2 (preflop charts, bots, table)
- **Charts** (`gto.charts`): Leakproof 6max-100bb-norake 1.0.0, CC BY 4.0, vendored unchanged with LICENSE and SOURCE.md (upstream commit b642f4f). 78 heads-up decisions; frequencies rounded to 1/6 (pairs) and 25% (other hands).
- **Chart-driven preflop tree**: `bet_menu.preflop.chart` (default: Leakproof) makes preflop legal actions exactly the chart's. A third player who could enter a heads-up pot gets a forced fold, so every flop is heads-up by construction (DESIGN §5's resampling isn't needed with this chart). An exhaustive walk of every chart line checks that the engine and chart agree.
- **Bots** (`gto.bots`): sample the chart for their hand class with the node-keyed draw. A statistical test checks convergence to chart frequencies (DESIGN §13).
- **Hands** (`gto.game`, `/api/hands`): a hand is seed + settings + hero actions, rebuilt on request. Each hero decision is stored with the state before it and its chart grade. Hands stop when the flop is reached (agreed for Stage 2), showing your equity vs the villain's actual hand. Preflop all-ins run out with seeded Monte Carlo equity.
- **Preflop grading** (`gto.game.preflop_grade`): verdicts are best / in the mix (≥ 10%) / mistake / forced / off-chart. Coaching is built from the chart: opening widths by seat, the opener's range, position, the call's price, and how the range reaching the spot splits.
- **Table UI**: six seats, menu-only buttons, action log, hand codes, learning/review modes, grade cards with frequency bars and a 13×13 range grid. CC BY credit in the footer.
- **Tests**: 107 backend tests (including the exhaustive tree walk, chart-mode property tests, bot convergence, and hands API flows) + 6 web tests. The UI was driven in headless Chromium (learning and review modes).

## Decisions made (beyond DESIGN.md)
- Stage 0: `node_path` excludes history; 1 bb = 100 chips; rake as basis points + chip cap; 6 players fixed; seeds as JSON strings; snapshots embed full settings; the preflop menu is provisional.
- Estimation tolerance: percentage *points* for percent answers, % of the answer for counts and ratios, % of the pot for bb answers.
- Timed and untimed modes are "near-exact": ±0.5 pts for most percents, ±2 pts for hand-vs-hand equity, ±0.1 for bb and SPR, exact for combos.
- `drill_attempts` adds columns to §11's sketch: mode, difficulty, seed, correct_answer, error, allowed_error, time_limit_ms (the speed target).
- Preflop hand-vs-hand uses a curated table rather than arbitrary hands (exact enumeration is too slow to compute live).
- Stage 2: chart source Leakproof (committed, CC BY); hands stop at the flop until Stage 3. The default preflop sizes now come from the chart: opens UTG/HJ 2bb, CO/BTN 2.5bb, SB 3bb; 3-bets 3x IP, 4.5x SB, 5.5x BB; 4-bets 2.1x IP / 2.65x OOP; then all-in. The default settings hash changed (no hands were stored before).
- v1 limitation from the chart: no squeezes, cold-calls of 3-bets, or overcalls (forced folds, shown as "not graded").

## Next
- **Stage 3**: postflop solver wrapper (check the postflop-solver licence: AGPL-3.0, and development suspended in Oct 2023; fallback TexasSolver), spot library/cache, postflop bots, EV-loss grading, review mode, flagging.

## Open questions
- WSL sees ~15 GB RAM; DESIGN.md assumes 32 GB+ for flop solves. Raise `memory=` in `.wslconfig` before Stage 3.
- Postflop `raise_cap` vs the solver's tree config (Stage 3).
- Heads-up-postflop resampling bias (DESIGN.md §14).
