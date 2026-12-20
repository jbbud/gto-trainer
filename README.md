# GTO Trainer

Personal 6-max NLHE GTO training platform: play hands against chart-driven bots with graded preflop decisions, and train poker math with coached drills. See `PROGRESS.md` for status. (The design doc, `DESIGN.md`, is kept local and not tracked; code comments refer to its sections.)

## Backend

Requires [uv](https://docs.astral.sh/uv/).

```bash
cd backend
uv sync                 # create .venv and install locked deps
uv run pytest           # run the test suite
uv run ruff check .     # lint
uv run mypy             # type-check (strict)
```

## Run the app

Build the web UI once, then the backend serves it at http://127.0.0.1:8765.
(Port 8765 because a Windows service on this machine already holds 8000; a browser on
`localhost:8000` would reach that instead of WSL.)

**From WSL (recommended; where this is developed and tested):**

```bash
# once: build the postflop solver (Rust; needs rustup). Without it, hands stop at the flop.
cd solver && CARGO_TARGET_DIR=~/.cache/gto-trainer/solver-target cargo build --release && cd ..
cd web && npm install && npm run build && cd ..
cd backend && uv run uvicorn gto.api.app:create_app --factory --port 8765
```

Solved flops are cached in `data/solutions/` (least recently used beyond 10 GB are deleted).
A new flop takes ~3 minutes to solve on this machine; upcoming hands are solved in the
background while you play, so you rarely wait. Set `GTO_SOLVER_BIN` to use a solver binary
elsewhere.

**From Windows PowerShell:** `uv` must be installed on Windows itself (a WSL install is
invisible to PowerShell), and the Windows environment must live in its own folder:
`backend/.venv` is a Linux virtualenv, and letting Windows `uv` rebuild it would break WSL.

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"   # once; then reopen the terminal
cd web; npm install; npm run build; cd ..
cd backend
$env:UV_PROJECT_ENVIRONMENT = ".venv-win"
uv run uvicorn gto.api.app:create_app --factory --port 8765
```

`uv` picks a Python 3.12, downloading one if needed. The project requires 3.12 because
eval7 ships Windows wheels only for 3.12. Conda's `(base)` environment does not matter.

For UI development, run the backend as above and `cd web && npm run dev`
(http://localhost:5173, proxies `/api` to port 8765).

Data lives in `data/gto.sqlite` (gitignored); set `GTO_DB_PATH` to use another file.

## Web

```bash
cd web
npm test            # vitest
npm run typecheck   # tsc
```

## Engine quick look

```python
from gto.engine import new_hand, legal_actions, apply_action
from gto.settings import ScenarioSettings
from gto.handcode import encode_for

cfg = ScenarioSettings()
s = new_hand(cfg, seed=12345)
print(legal_actions(s))
print(encode_for(12345, cfg))   # shareable hand code
```

## License

Copyright (C) 2026 the GTO Trainer contributors. This program is free software: you can
redistribute it and/or modify it under the terms of the GNU Affero General Public License,
version 3 or (at your option) any later version. See `LICENSE`. The postflop solver it builds
on (b-inary/postflop-solver) is AGPL-3.0-or-later.

The vendored preflop chart data keeps its own license (CC BY 4.0, below).

## Credits

Preflop ranges: Leakproof 6max-100bb-norake 1.0.0
(https://github.com/a-hanamoto/leakproof-preflop-ranges), CC BY 4.0
(https://creativecommons.org/licenses/by/4.0/). Data unchanged; see
`backend/src/gto/charts/data/leakproof-6max-100bb-norake-1.0.0/SOURCE.md`.
