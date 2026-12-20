"""Side-pot construction and payout."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from gto.engine.state import PotResult, postflop_rank


@dataclass(frozen=True)
class Pot:
    amount: int
    eligible: tuple[int, ...]


def build_pots(committed: Sequence[int], folded: Sequence[bool]) -> list[Pot]:
    """Layer contributions into a main pot and side pots.

    Layer boundaries are the distinct contribution levels of live (non-folded) players.
    Folded players' chips fill layers up to what they put in but they are never eligible.
    The top layer may have a single eligible player: that is an uncalled bet returned.
    """
    live_levels = sorted({c for c, f in zip(committed, folded, strict=True) if not f and c > 0})
    pots: list[Pot] = []
    prev = 0
    for level in live_levels:
        amount = sum(min(c, level) - min(c, prev) for c in committed)
        eligible = tuple(
            i
            for i, (c, f) in enumerate(zip(committed, folded, strict=True))
            if not f and c >= level
        )
        if amount:
            if pots and pots[-1].eligible == eligible:
                pots[-1] = Pot(pots[-1].amount + amount, eligible)
            else:
                pots.append(Pot(amount, eligible))
        prev = level
    # Dead money above the highest live level (cannot happen in legal play; kept for safety).
    leftover = sum(max(0, c - prev) for c in committed)
    if leftover:
        if not pots:
            raise ValueError("chips committed but no live player")
        pots[-1] = Pot(pots[-1].amount + leftover, pots[-1].eligible)
    return pots


def award(
    pots: Sequence[Pot], strengths: Sequence[int | None], n_players: int
) -> tuple[list[PotResult], list[int]]:
    """Split each pot among its best eligible hands.

    ``strengths[i]`` is None for players without a hand to show; a pot whose eligible set
    has a single player goes to them regardless. Odd chips go one at a time to winners in
    postflop order starting left of the button (SB first).
    """
    payouts = [0] * n_players
    results: list[PotResult] = []
    for pot in pots:
        if len(pot.eligible) == 1:
            winners: tuple[int, ...] = pot.eligible
        else:
            scored = [(strengths[i], i) for i in pot.eligible]
            if any(s is None for s, _ in scored):
                raise ValueError("contested pot needs strengths for all eligible players")
            best = max(s for s, _ in scored if s is not None)
            winners = tuple(sorted((i for s, i in scored if s == best), key=postflop_rank))
        base, rem = divmod(pot.amount, len(winners))
        shares = tuple(base + (1 if k < rem else 0) for k in range(len(winners)))
        for w, sh in zip(winners, shares, strict=True):
            payouts[w] += sh
        results.append(PotResult(pot.amount, pot.eligible, winners, shares))
    return results, payouts
