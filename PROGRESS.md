# Progress

## Done — Stage 0 (engine foundation)
- **Scaffolding**: `backend/` Python 3.12 package `gto`, managed with `uv` (lockfile committed). Dev tools: pytest, hypothesis, ruff, mypy (strict).
- **Cards** (`gto.cards`): ints 0..51, `"As"` strings at every boundary.
- **Seeded RNG** (`gto.rng`): BLAKE2b `derive(seed, domain, *path)` feeds a local counter-mode `HashRng`. There is no global or streaming state. Bot draws use `node_draw(seed, (street, position, nth decision), salt)`. Golden tests pin the derivation.
- **Settings** (`gto.settings`):
  - `ScenarioSettings` is hashed and contains no floats. `UserPrefs` is not hashed.
  - Stage 4/5 knobs exist as fields but are rejected unless neutral.
- **Hand codes** (`gto.handcode`): version|seed|settings-hash|checksum → 31 Crockford base32 chars in groups of 4. Settings are resolved by hash. If the hash is unknown, codes fall back to default settings with the same cards and hero seat.
- **Evaluator** (`gto.evaluator`): eval7 (MIT), cross-checked against treys in tests.
- **Engine** (`gto.engine`): pure `new_hand / legal_actions / apply_action / replay`. It covers:
  - antes and blinds
  - the menu-restricted betting tree
  - min-raise rules and incomplete all-in raises that don't reopen betting
  - side pots and odd chips
  - all-in runouts and showdown
- **Serialization**: `state_to_json / state_from_json`, versioned and self-contained (the full settings are embedded). Loading replays the history from the seed and rejects mismatches.
- **Tests**: 69 passing. They cover:
  - property tests: chip conservation, legal actions, side pots/payouts, and a JSON round-trip at every decision point
  - replay from seed
  - deal reproduction from a hand code
  - identical bot draws at the same node key across different hero lines

## Decisions made during Stage 0 (beyond DESIGN.md)
- `node_path` = (street, actor position, actor's decision index on that street, salt). History is excluded on purpose, so counterfactual lines share draws.
- Chips: 1 bb = 100. Actions carry raise-to amounts plus the menu label.
- Rake is stored as `pct_bp` (basis points) and `cap` (chips) to keep hashed settings free of floats.
- `players` is fixed at 6 for now.
- Hero position is drawn from the seed. Cards are dealt by position.
- The state snapshot embeds the full settings as well as the hash.
- Seeds are JSON strings, because JavaScript loses precision above 2^53.
- The preflop menu is provisional: open 2.5bb (SB 3bb), 3-bet 3x IP / 4x OOP, 4-bet 2.2x, then all-in; no limps. Squeezes use the 3-bet size.

## Next
- **Stage 1 (math drills)**: generators, timed/estimation/untimed modes, SQLite schema with migrations. That schema includes the `settings(hash, json)` table that hand codes rely on.
- **Stage 2**: research preflop chart sources, then charts, bot preflop play, and the table UI.

## Open questions
- Preflop chart source (Stage 2). The menu sizes must match whatever charts are chosen.
- WSL currently sees ~15 GB RAM. DESIGN.md assumes 32 GB+ for flop solves, so raise `memory=` in `.wslconfig` before Stage 3.
- Postflop `raise_cap` semantics should be aligned with the solver's tree config in Stage 3.
- Heads-up-postflop resampling bias (DESIGN.md section 14).
