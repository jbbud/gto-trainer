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

## Decisions made (beyond DESIGN.md)
- Stage 0: `node_path` excludes history; 1 bb = 100 chips; rake as basis points + chip cap; 6 players fixed; seeds as JSON strings; snapshots embed full settings; the preflop menu is provisional.
- Estimation tolerance: percentage *points* for percent answers, % of the answer for counts and ratios, % of the pot for bb answers.
- Timed and untimed modes are "near-exact": ±0.5 pts for most percents, ±2 pts for hand-vs-hand equity, ±0.1 for bb and SPR, exact for combos.
- `drill_attempts` adds columns to §11's sketch: mode, difficulty, seed, correct_answer, error, allowed_error, time_limit_ms (the speed target).
- Preflop hand-vs-hand uses a curated table rather than arbitrary hands (exact enumeration is too slow to compute live).

## Next
- **Stage 2**: research preflop chart sources (mixed frequencies, licence, provenance) and align the preflop menu; then charts, bot preflop play, and the table UI.

## Open questions
- Preflop chart source (Stage 2).
- WSL sees ~15 GB RAM; DESIGN.md assumes 32 GB+ for flop solves. Raise `memory=` in `.wslconfig` before Stage 3.
- Postflop `raise_cap` vs the solver's tree config (Stage 3).
- Heads-up-postflop resampling bias (DESIGN.md §14).
