"""Settings models.

Two groups:

* ``ScenarioSettings`` -- everything that affects the deal, the betting tree, or bot behavior.
  It is canonicalized and hashed; the hash goes into the hand code.
* ``UserPrefs`` -- UI and grading preferences that never change what happens at the table.
  Not hashed.

Hashed settings contain no floats (sizes are strings, dials are integer percents) so the
canonical JSON, and therefore the hash, is identical on every machine.

Fields for later stages are present now (so stored settings never need a migration) but
must stay at their neutral defaults until the stage that implements them; validation
rejects non-neutral values instead of silently ignoring them.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, JsonValue, model_validator

from gto.charts import CHART_SETS, DEFAULT_CHART

SETTINGS_SCHEMA_VERSION: Literal[1] = 1

POSITIONS: tuple[str, ...] = ("UTG", "HJ", "CO", "BTN", "SB", "BB")
"""Preflop action order. Index into this tuple is the engine's player index."""

PositionName = Literal["UTG", "HJ", "CO", "BTN", "SB", "BB"]

# --- bet-size grammar (matches postflop-solver's size strings where they overlap) -----------
#   "33%"   fraction of the pot after calling (for a first bet: of the pot)
#   "2.5x"  raise to a multiple of the current bet
#   "2.5bb" raise/bet to an absolute number of big blinds (preflop opens)
#   "a"     all-in
_SIZE_RE = re.compile(r"^(?:(\d+(?:\.\d+)?)(%|x|bb)|a)$")


def _validate_size(s: str) -> str:
    m = _SIZE_RE.match(s)
    if not m:
        raise ValueError(f"bad bet size {s!r}; expected e.g. '33%', '2.5x', '2.5bb', 'a'")
    if m.group(1) is not None and float(m.group(1)) <= 0:
        raise ValueError(f"bet size must be positive: {s!r}")
    if m.group(2) == "x" and float(m.group(1)) <= 1:
        raise ValueError(f"multiplier must exceed 1: {s!r}")
    return s


BetSize = Annotated[str, AfterValidator(_validate_size)]
Pct = Annotated[int, Field(ge=0, le=100)]


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", populate_by_name=True)


class TableSettings(_Model):
    players: Literal[6] = 6
    sb: int = Field(50, gt=0)
    bb: int = Field(100, gt=0)
    ante: int = Field(0, ge=0)
    stack: int = Field(10_000, gt=0)
    """Starting stack in chips for every player (cash game: reset each hand). 1 bb = ``bb``."""

    @model_validator(mode="after")
    def _check(self) -> TableSettings:
        if self.sb > self.bb:
            raise ValueError("sb must not exceed bb")
        if self.stack <= self.bb + self.ante:
            raise ValueError("stack must exceed bb + ante")
        return self


class PreflopMenu(_Model):
    chart: str | None = DEFAULT_CHART
    """Preflop chart set (gto.charts). When set, preflop legal actions are exactly the chart's
    actions at each node (forced fold where the chart has no node) and the size fields below
    are unused. None = generic menu from the size fields (used by engine tests)."""
    open: tuple[BetSize, ...] = ("2.5bb",)
    sb_open: tuple[BetSize, ...] = ("3bb",)
    three_bet_ip: tuple[BetSize, ...] = ("3x",)
    three_bet_oop: tuple[BetSize, ...] = ("4x",)
    four_bet: tuple[BetSize, ...] = ("2.2x",)
    five_bet: tuple[BetSize, ...] = ()
    allin: bool = True
    limp: bool = False
    """If False, first-in players (including SB) may only fold or raise."""

    @model_validator(mode="after")
    def _known_chart(self) -> PreflopMenu:
        if self.chart is not None and self.chart not in CHART_SETS:
            raise ValueError(f"unknown chart set {self.chart!r}; known: {sorted(CHART_SETS)}")
        return self


class StreetMenu(_Model):
    bet: tuple[BetSize, ...]
    raise_: tuple[BetSize, ...] = Field(("3x",), alias="raise")
    allin: bool = True


class BetMenu(_Model):
    preflop: PreflopMenu = PreflopMenu()
    # "Middle" postflop menu (benchmarked Stage 3 choice): two flop sizes, one turn and one
    # river size, a 3x raise on every street; all-ins come from the thresholds below.
    flop: StreetMenu = StreetMenu(bet=("33%", "75%"))
    turn: StreetMenu = StreetMenu(bet=("66%",))
    river: StreetMenu = StreetMenu(bet=("75%",))
    postflop: Literal["solver", "menu"] = "solver"
    """"solver": postflop legal actions are exactly the postflop solver's action tree built
    from the street menus below (gto.solver.tree), so every action maps to a solved node.
    "menu": the engine's own generic size rules (engine tests)."""
    raise_cap: int | None = Field(None, ge=0)
    """Menu mode only: after this many raises on a street only all-in remains."""
    allin_threshold_pct: int | None = Field(15, ge=0)
    """Force all-in when the stack left behind after the bet is called would be <= this
    percent of the pot (solver: force_allin_threshold = pct / 100)."""
    add_allin_threshold_pct: int = Field(150, ge=0)
    """Solver mode: offer all-in when it is at most this percent of the pot."""
    merging_threshold_pct: int = Field(10, ge=0)
    """Solver mode: merge bet sizes closer than this (PioSOLVER-style merging)."""

    @model_validator(mode="after")
    def _solver_compatible(self) -> BetMenu:
        if self.postflop == "solver":
            if self.raise_cap is not None:
                raise ValueError("raise_cap is not supported with postflop='solver'")
            for street in (self.flop, self.turn, self.river):
                for size in (*street.bet, *street.raise_):
                    if size.endswith("bb"):
                        raise ValueError(f"postflop size {size!r}: use N%, Nx or a")
                for size in street.bet:
                    if size.endswith("x"):
                        raise ValueError(f"bet size {size!r}: a first bet cannot be Nx")
        return self


class HeroSettings(_Model):
    position: Literal["random", "UTG", "HJ", "CO", "BTN", "SB", "BB"] = "random"
    """"random" draws hero's position from the seed."""


class LeakSettings(_Model):  # Stage 4
    fold: Pct = 0
    call: Pct = 0
    aggr: int = Field(0, ge=-100, le=100)
    """Positive = over-aggressive, negative = passive."""
    sizing: Pct = 0


class BotSettings(_Model):  # Stage 4
    deviation: Pct = 0
    leaks: LeakSettings = LeakSettings()
    noise_mode: Literal["fresh", "persistent"] = "fresh"
    jitter: Pct = 0

    @model_validator(mode="after")
    def _stage4(self) -> BotSettings:
        if (
            self.deviation
            or self.jitter
            or self.noise_mode != "fresh"
            or self.leaks != LeakSettings()
        ):
            raise ValueError("bot deviation/leaks/noise are not implemented until Stage 4")
        return self


class RakeSettings(_Model):  # Stage 5
    pct_bp: int = Field(0, ge=0, le=10_000)
    """Rake in basis points (500 = 5%)."""
    cap: int = Field(0, ge=0)
    """Rake cap in chips."""
    no_flop_no_drop: bool = True


class ScenarioKnobs(_Model):
    heads_up_postflop: bool = False
    """True: a pot with three or more players at the flop ends there for the hero (DESIGN v1's
    heads-up constraint; hands stored before multiway play keep True and replay unchanged).
    False: multiway pots are played on with the multiway solver (if built)."""
    # --- Stage 5 stubs: must remain neutral until implemented -----------------------------
    action_line: str | None = None
    """Preflop spot to practise (needs a fixed hero seat and a chart): "open" (folded to you)
    or "vs_open:<SEAT>" (that seat opens, everyone else folds to you). Deals are drawn until the
    bots' chart play produces it; see gto.game.lookahead.matches_line."""
    stack_depth_bb: int | None = Field(None, gt=0)
    rake: RakeSettings = RakeSettings()
    board_filter: JsonValue = None
    hero_hand: str | None = None
    range_constraints: JsonValue = None

    @model_validator(mode="after")
    def _stage5(self) -> ScenarioKnobs:
        stubs = {
            "stack_depth_bb": self.stack_depth_bb,
            "board_filter": self.board_filter,
            "hero_hand": self.hero_hand,
            "range_constraints": self.range_constraints,
        }
        active = [k for k, v in stubs.items() if v is not None]
        if self.rake != RakeSettings():
            active.append("rake")
        if active:
            raise ValueError(f"not implemented until Stage 5: {', '.join(active)}")
        return self


class ScenarioSettings(_Model):
    schema_version: Literal[1] = SETTINGS_SCHEMA_VERSION
    table: TableSettings = TableSettings()
    bet_menu: BetMenu = BetMenu()
    hero: HeroSettings = HeroSettings()
    bots: BotSettings = BotSettings()
    scenario: ScenarioKnobs = ScenarioKnobs()

    @model_validator(mode="after")
    def _check_action_line(self) -> ScenarioSettings:
        line = self.scenario.action_line
        if line is None:
            return self
        seat = self.hero.position
        if seat == "random":
            raise ValueError("action_line needs a fixed hero seat")
        if self.bet_menu.preflop.chart is None:
            raise ValueError("action_line needs a preflop chart")
        if line == "open":
            if seat == "BB":
                raise ValueError("the BB is never first in (folded to the BB is a walk)")
            return self
        kind, _, opener = line.partition(":")
        if kind != "vs_open" or opener not in POSITIONS[:5]:
            raise ValueError("action_line must be 'open' or 'vs_open:<UTG|HJ|CO|BTN|SB>'")
        if POSITIONS.index(opener) >= POSITIONS.index(seat):
            raise ValueError(f"{opener} acts after {seat}, so it cannot open before you")
        return self

    @model_validator(mode="after")
    def _chart_matches_table(self) -> ScenarioSettings:
        chart = self.bet_menu.preflop.chart
        if chart is not None:
            g, t = CHART_SETS[chart].game, self.table
            have = (t.players, t.sb, t.bb, t.ante, t.stack)
            if have != (g.players, g.sb, g.bb, g.ante, g.stack):
                raise ValueError(
                    f"chart {chart} is for players={g.players} sb={g.sb} bb={g.bb} "
                    f"ante={g.ante} stack={g.stack}; set bet_menu.preflop.chart to null to "
                    "use other table settings"
                )
        return self

    def to_json_obj(self) -> dict[str, Any]:
        return self.model_dump(mode="json", by_alias=True)

    @classmethod
    def from_json_obj(cls, obj: Any) -> ScenarioSettings:
        return cls.model_validate(obj)

    def canonical_json(self) -> str:
        return canonical_settings_json(self.to_json_obj())

    def hash_bytes(self) -> bytes:
        """8-byte BLAKE2b of the canonical JSON; goes into the hand code."""
        return settings_hash_of(self.to_json_obj())

    def hash_hex(self) -> str:
        return self.hash_bytes().hex()


class UserPrefs(_Model):
    """Not hashed: never affects the deal, tree, or bots."""

    feedback_mode: Literal["learning", "review"] = "learning"
    chart_accept_threshold_pct: Pct = 10
    """Preflop: an action with chart frequency >= this is 'acceptable' (DESIGN.md 6.1)."""
    within_mix_threshold_pct: Pct = 10
    """Postflop: solver frequency above which a pick is flagged 'within the mix'."""


def canonical_settings_json(obj: dict[str, Any]) -> str:
    _reject_floats(obj)
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def settings_hash_of(obj: dict[str, Any]) -> bytes:
    """Hash of a settings JSON object exactly as given. Use this to verify stored settings:
    parsing old settings adds newer fields with defaults, which would change the hash."""
    return hashlib.blake2b(
        canonical_settings_json(obj).encode("utf-8"), digest_size=8, person=b"gto-settings-v1"
    ).digest()


def _reject_floats(obj: Any, path: str = "$") -> None:
    if isinstance(obj, float):
        raise ValueError(f"float in hashed settings at {path}; use ints or size strings")
    if isinstance(obj, dict):
        for k, v in obj.items():
            _reject_floats(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _reject_floats(v, f"{path}[{i}]")
