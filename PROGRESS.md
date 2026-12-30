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

## Done — Stage 3 (postflop solver, bots, grading, review)
- **License**: the repo is AGPL-3.0-or-later (required by the solver); Leakproof data stays CC BY 4.0.
- **Solver** (`solver/`): JSON-lines CLI around b-inary/postflop-solver.
  - Pinned to rev `9d1509f`, with bincode pinned to 2.0.0-rc.3, the version upstream was written against.
  - Commands: tree, memory, solve (streams progress), query.
  - Upstream development has been suspended since Oct 2023; TexasSolver's repos are gone.
- **Tree port** (`gto.solver.tree`): an exact Python port of the solver's action-tree construction, verified node by node against the Rust tree. With `bet_menu.postflop="solver"` (default), postflop legal actions are exactly the solved tree's.
- **Spots and library** (`gto.solver.spot/library/manager`):
  - Ranges come from the chart lines actually taken.
  - Boards are canonicalized by suit, so one solve covers up to 24 flops.
  - Keyed by chart, line, board, tree and target. Solved on demand with progress over SSE.
  - Separate solve/query processes; urgent spots jump the prefetch queue.
  - 10 GB LRU cache that never evicts queued or flagged spots.
- **Lookahead** (`gto.game.lookahead`): fresh hands come from pre-generated seeds. Each upcoming hand's flop spot (assuming you play the chart's top action) is solved in the background.
- **Postflop bots and grading** (`gto.game.postflop`):
  - Bots sample the solver strategy for their combo with the node-keyed draw.
  - Your decisions are graded by EV loss in bb (best / in the mix / small / mistake / blunder / not graded if off-range), with coaching built from the solver output: equity vs range, the price, SPR, how the range plays, and the EV of each option.
  - A hand ends for you as soon as you fold.
- **UI**: postflop play, solving panel, solver status line, postflop grade cards (frequencies and EVs), flags, EV lost per hand and per session.
- **Tests**: 113 backend tests. They include:
  - a tree port vs Rust comparison;
  - a real tiny solve with a full hand replay;
  - the API solve → play → flag flow;
  - lookahead prediction, priority, and LRU eviction.

  The UI was driven in headless Chromium (solving panel, postflop grades, flags).

## Done — Stage 6 drills (pulled forward ahead of Stage 4, at your request)
- **Train page** (`gto.train`, `/api/train/*`, web `TrainPage`), three modes. Every question is a real game state at your decision, so grading and coaching are the table's own. Questions are tokens the server rebuilds; answers are logged to `drill_attempts` (`train_*`) with per-mode stats.
  - **Preflop quiz**: a chart decision point with a hand biased toward mixed classes (~1/3 of questions); filter by seat and situation (open / vs open / vs 3-bet / vs 4-bet+).
  - **Postflop spots**: from solved spots. The drill walks the solver tree with the range's own frequencies to a flop/turn/river decision and gives you a combo sampled from your reach-weighted range there. Filter by matchup. "Prepare 5 more spots" queues solves for spots drawn from bot-only hands (lines appear as often as in play).
  - **Flagged replay**: any flagged decision, replayed from its saved state.
- Solved spots now record their origin (settings, seed, preflop actions; migration 0004). Spots solved before this change have no origin and can't be drilled; new play, lookahead and "prepare" fill the pool.
- Tests: 116 backend. The UI was driven in headless Chromium for all three modes.

## Done — Review: hand history and leak report (part of Stage 7, pulled forward)
- **Leak report** (`gto.analytics`, `/api/history/leaks`): graded decisions from the table and from Train drills, grouped by spot.
  - Preflop categories: seat + open / vs open / vs 3-bet / vs 4-bet+. Postflop: street, facing a bet or not, pot type, IP/OOP.
  - Each mistake gets a direction (e.g. "folds too much", "bets where the solver checks").
  - Ranked by mistakes preflop and by EV lost postflop; categories need 3+ decisions to rank.
  - "Drill this" opens Train with matching filters. Source filter (table / drills / both) and period.
- **Hand history** (`/api/history/hands`): a summary is stored as each hand progresses; older hands are summarized once, read-only (backfill never starts a solve). Open a hand to see its log and graded decisions with flags; unfinished hands can be continued at the table (`#table?hand=ID`).
- Preflop grades and Train answers now store structured spot metadata (Train answers from before this change don't count in the report).
- Tests: 119 backend. The Review page was driven in headless Chromium against a copy of the real database.

## Done — Postflop range views
- Every postflop grade (table, drills, flagged replay) carries the whole range at that node (`gto.game.ranges`):
  - a 13x13 grid of the solver's action mix per hand class, faded by how much of the class is in range;
  - a split by hand strength (strong / overpair-top pair / weaker pairs / draws / air) with each group's share and action mix.
- "What to notice" names your hand's group and how the solver plays that group. Grade cards have a "Whole range in this spot" section; bet sizes get distinct shades.
- Tests: 131 backend (including hand-group cases and range-view invariants in the end-to-end solve test).

## Done — Seat/spot selection and the opponent's range
- **Seat and spot at the table** (Stage 5 knob, partly):
  - Pick your seat, and optionally "folded to you" or "facing an open from <seat>" (`scenario.action_line`).
  - Deals are drawn until the bots' chart play produces the spot (under 20 ms per deal), so hand codes replay exactly.
  - The lookahead keeps a queue per settings.
- **Opponent's range** (deliberately placed):
  - Main place: the grade card, beside your own range, because comparing ranges is how you read range and nut advantage. Postflop shows their hand-strength groups and a density grid, plus a "Range check" sentence in What to notice. Preflop, facing a raise, shows the raiser's chart range and width.
  - Study mode (off by default, at the table and in Train) shows the opponent's range before you decide. Estimating it yourself is the skill being trained, so it's opt-in.
  - The solver wrapper's query now also returns the opponent's combos, reach weights and equity.
- Tests: 133 backend. The UI was driven in headless Chromium (seat/spot filter, study panels, range columns).

## Done — Spaced repetition (part of Stage 7, pulled forward)
- **Review queue** (`gto.review`, `/api/review/*`, Train page "Review queue" tab, a tile on Review):
  - What gets queued: table mistakes/blunders, wrong Train answers, and flagged decisions; earlier ones are backfilled.
  - Each item replays the exact spot.
  - Schedule: wrong → 10 minutes; right → 1 day, 3 days, then interval × ease; 21+ days counts as mastered.
  - Solves behind queued items are kept out of cache eviction.
  - Review answers are logged separately, so repeats don't skew the leak report.
  - Items whose spot can't be rebuilt are retired; postflop items are only skipped while the solver is unavailable.
- **Fix**: snapshots and hand codes stored under older settings schemas are verified against the settings as stored. Your three earliest decisions failed to load before this.
- Tests: 138 backend. Checked against a consistent snapshot of the real database (16 spots queued from your history).

## Done — Preflop subgame solver; squeeze spots and omitted replies (no forced folds there)
- **Why**: the chart only covers heads-up lines. A third player was forced to fold (squeeze / overcall / cold 4-bet spots: 6.4% of your first decisions, 22.5% in the BB), and the 17 replies to 100bb shoves the chart never makes were missing, so such a shove won automatically.
- **Decision-log change (approved by you)**: DESIGN listed "self-written preflop solver" as a non-goal. We now have a small one, used only where Leakproof has no node. Leakproof nodes are never overridden; the loader rejects a computed node that collides with one.
- **Solver** (`gto.preflop_solver`):
  - A 169×169 class equity table (seeded Monte Carlo) with card-removal weights; CFR+ over hand classes.
  - Flops are valued with a realization model (position, suitedness, pairs, connectedness, high cards, pot size, initiative, flatting), calibrated against 9 Leakproof "facing an open" spots and checked on 6 held out: top action agrees for 82–88% of BB defense combos and 95–99% in raise-or-fold spots.
  - `mw`: 4 players (opener, BTN caller, SB, BB) for open + flat spots. Heads-up flops use exact class equities; 3–4-way flops an independence approximation.
  - Squeeze sizes follow the chart's conventions: 4.5x (SB) / 5.5x (BB) the open plus one open per caller; 4-bets 2.1x IP / 2.65x OOP; then all-in.
- **Overlay chart** `leakproof-6max-100bb-norake-1.0.0+computed-1` (new default; the plain Leakproof id still loads, so old hands and codes replay unchanged): `gto/charts/data/overlay-computed-1.json`, generated by `python -m gto.preflop_solver.overlay` (~6 min). It holds the 17 omitted replies and every SB/BB decision after an open and a BTN flat, plus everything after a squeeze. Regenerating with different output needs a new overlay id.
- **Grading and quiz**: computed spots are graded like chart spots, with a note that the strategy is computed and approximate, and their own takeaways. New quiz filters "Facing an open and a call (squeeze)" and "Facing an open and a 3-bet (cold)"; "Facing a 3-bet" now means you are already in the pot. Computed spots are picked by how often they really come up (Leakproof's spots keep their uniform weight), so they are ~7% of "Any situation" questions, matching real play; the first version picked them uniformly and they were 93%. The leak report has matching categories (vs open + call, cold vs 3-bet).
- **Multiway pots** (overcalls): the hand stops at the flop and shows each player's exact equity. There is no multiway postflop solver yet.
- **Cold 4-bet spots** (overlay `computed-2`, the new default; `computed-1` stays frozen so hands played with it replay unchanged): after an open and a 3-bet, each player behind may fold, cold-call, cold 4-bet or shove; after a cold call the rest may fold or shove. 20 spots, up to six players. If everyone behind folds, the line is back on Leakproof's heads-up nodes, which the subtree leaves fixed. The opener's reply to a 3-bet shove is re-solved with the players behind included. With this, the default chart has no forced folds left (0 in a 20k-hand bot simulation, down from 5.3% of preflop decisions).
  - What it plays: players behind continue 4–7%: cold 4-bet ~3% (AA, KK, AK, AQs, KQs, some JJ/TT), cold call 0.5–3% (mostly QQ–99), and shoves ~1–2% from the blinds facing an SB 3-bet. More linear than commercial solvers (few bluffs).
- **What it plays**: SB squeezes ~10% over an open and a BTN flat and almost never flats; BB calls 14–18% and squeezes 9–10%, and calls 31–38% when the SB overcalls too. The BB's calling looks low next to commercial solvers (~25–30%); the squeeze ranges are linear (88+, broadways, the better suited aces). 3-way flops come up in 0.5% of hands.
- Tests: 149 backend. Driven in headless Chromium: squeeze and cold quizzes, a BB overcall to a 3-way flop, and a cold spot at the table.

## Done — Multiway postflop (DESIGN Stage 7 "approximate multiway mode")
- **Solver**: no open-source multiway postflop solver exists (only commercial ones), so it is our own: `gto-mw-solver`, a second binary in `solver/` (same JSON-lines protocol as `gto-solver`).
  - **Method**: chance-sampled vector CFR (linear weights) for 2–4 players. Flop strategies are exact per hand, turn per (turn card, hand); river hands share strategies by strength bucket in the main solve. A full-resolution 3-way solve would need ~140 GB per flop. Showdowns are exact heads-up; with 3+ players, card overlap between opponents is ignored.
  - **River re-solve**: river decisions are solved exactly per hand from each player's reach at the river (~0.5 s, deterministic, cached).
  - **EVs**: flop and turn EVs are recorded during the solve (second half), so queries are instant.
- **Validation against postflop-solver** (same heads-up tree, `scripts/validate_mw_solver.py`):
  - Flop root 96.9% check vs 97% (100k iterations).
  - EVs per hand: flop within ~0.05bb, turn ~0.11bb, river (re-solved) ~0.17–0.24bb.
  - The river from the main solve alone was 0.4–0.55bb off; more buckets or iterations did not help, so the river is re-solved.
- **In the game**:
  - Multiway legal actions come from `gto.solver.mwtree`'s N-player tree. Its rules are postflop-solver's (identical to its tree for two players without a raise cap). The multiway menu: flop 33%, turn 66%, river 75%, raises 3x; a bet and one raise on the flop, bet / call / fold on the turn and river (1,281 decisions for a 3-way pot).
  - Multiway spots have their own cache keys and carry every seat's range, dropping hand classes played under 1%. They are solved on demand or by lookahead (20k iterations, ~3–5 min).
  - Bots sample the solved strategy (river from the re-solve). Grading uses every opponent still in: SPR, equity against all of them, and per-opponent ranges in the grade card and in study mode. The solving panel shows iteration progress (multiway solves have no exploitability measure).
- **Settings**: `scenario.heads_up_postflop` is now real and defaults to false. True keeps multiway pots ending at the flop, which is how hands stored before this replay. The default settings hash changed.
- **Tests**: 159 backend. One end-to-end test solves a 3-way pot, plays it to the end with grading, and checks the replay is identical (river re-solves included). Driven in headless Chromium: a BB overcall to a 3-way flop, the solve, grades, and the hand played to the end.
- **Not yet**: the multiway menu is a code constant (`gto.solver.mwtree`), not a setting. If it ever changes, it must move into settings so old multiway hands keep replaying.

## Decisions made (beyond DESIGN.md)
- Stage 0: `node_path` excludes history; 1 bb = 100 chips; rake as basis points + chip cap; 6 players fixed; seeds as JSON strings; snapshots embed full settings; the preflop menu is provisional.
- Estimation tolerance: percentage *points* for percent answers, % of the answer for counts and ratios, % of the pot for bb answers.
- Timed and untimed modes are "near-exact": ±0.5 pts for most percents, ±2 pts for hand-vs-hand equity, ±0.1 for bb and SPR, exact for combos.
- `drill_attempts` adds columns to §11's sketch: mode, difficulty, seed, correct_answer, error, allowed_error, time_limit_ms (the speed target).
- Preflop hand-vs-hand uses a curated table rather than arbitrary hands (exact enumeration is too slow to compute live).
- Stage 2: chart source Leakproof (committed, CC BY); hands stop at the flop until Stage 3. The default preflop sizes now come from the chart: opens UTG/HJ 2bb, CO/BTN 2.5bb, SB 3bb; 3-bets 3x IP, 4.5x SB, 5.5x BB; 4-bets 2.1x IP / 2.65x OOP; then all-in. The default settings hash changed (no hands were stored before).
- v1 limitation from the chart: no squeezes, cold-calls of 3-bets, or overcalls (forced folds, shown as "not graded"). Squeezes and overcalls are now computed (see the preflop solver section); cold 4-bets remain.
- Stage 3: postflop menu is the benchmarked "middle" tree (flop 33/75%, turn 66%, river 75%, 3x raises, all-ins by threshold; 3.3 min / 2.6 GB / 545 MB per flop vs 17.7 min / 7.3 GB / 1.4 GB for DESIGN's two-size menu). Random flops rarely repeat (8.5% after 20k simulated hands), so background lookahead solving replaces an overnight flop library for normal play.

## Next
- **Stage 4**: deviation dial, leak types, noise model, persistent bot profiles (revealed in review).
- Remaining ideas: Stage 4 bots (deferred until baseline play is solid), more Stage 5 knobs (stack depth needs charts for other depths; rake; board-texture filters), frequency-match reports (Stage 7). Stage 4 bots deferred until your baseline GTO play is solid (watch postflop EV lost per decision in Review).

## Open questions
- `.wslconfig` now sets `memory=24GB`; it takes effect after `wsl --shutdown` (not yet run).
- Solve accuracy target is 0.5% of pot. Single-hand EV loss is noisy and only as good as the tree abstraction (DESIGN §8 caveat). Postflop grading needs your hand in the chart range, so off-chart preflop play is not graded postflop.
- Heads-up-postflop resampling bias (DESIGN.md §14).
