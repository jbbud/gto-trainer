# GTO Trainer

Personal 6-max NLHE GTO training platform. See `DESIGN.md` for the design and `PROGRESS.md` for status.

## Backend

Requires [uv](https://docs.astral.sh/uv/).

```bash
cd backend
uv sync                 # create .venv and install locked deps
uv run pytest           # run the test suite
uv run ruff check .     # lint
uv run mypy             # type-check (strict)
```

Quick look at the engine:

```python
from gto.engine import new_hand, legal_actions, apply_action
from gto.settings import ScenarioSettings
from gto.handcode import encode_for

cfg = ScenarioSettings()
s = new_hand(cfg, seed=12345)
print(legal_actions(s))
print(encode_for(12345, cfg))   # shareable hand code
```
