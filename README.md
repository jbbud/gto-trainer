# GTO Trainer

Personal 6-max NLHE GTO training platform. See `PROGRESS.md` for status. (The design doc, `DESIGN.md`, is kept local and not tracked; code comments refer to its sections.)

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

Build the web UI once, then the backend serves it:

```bash
cd web && npm install && npm run build && cd ..
cd backend && uv run uvicorn gto.api.app:create_app --factory --port 8000
# open http://127.0.0.1:8000
```

For UI development, run the backend as above and `cd web && npm run dev`
(http://localhost:5173, proxies `/api` to port 8000).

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
