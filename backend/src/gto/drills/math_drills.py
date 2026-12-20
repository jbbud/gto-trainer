"""Arithmetic drills: pot odds, MDF/alpha, bluff ratio, EV, SPR."""

from __future__ import annotations

from fractions import Fraction as F

from gto.drills.base import Question, choice, fmt_bb, fmt_num, pct, steps
from gto.rng import HashRng
from gto.settings import POSITIONS

Facts = tuple[tuple[str, str], ...]

HALF = F(1, 2)


def _pot_and_bet(rng: HashRng, d: int) -> tuple[F, F]:
    """Pot and bet sizes whose difficulty grows with ``d``."""
    if d == 1:
        pot = F(choice(rng, [6, 12, 18, 24, 30]))
        frac = choice(rng, [F(1, 3), F(1, 2), F(2, 3), F(1)])
    elif d == 2:
        pot = F(12 * (1 + rng.randbelow(5)))
        frac = choice(rng, [F(1, 4), F(1, 3), F(1, 2), F(2, 3), F(3, 4), F(1)])
    elif d == 3:
        pot = steps(rng, F(3), F(60), HALF)
        frac = steps(rng, F(1, 5), F(3, 2), F(1, 20))
    else:
        pot = steps(rng, F(2), F(150), HALF)
        frac = steps(rng, F(1, 5), F(5, 2), F(1, 20))
    bet = max(HALF, round(pot * frac * 2) / F(2)) if d >= 3 else pot * frac
    return pot, bet


def pot_odds(rng: HashRng, d: int, seed: int) -> Question:
    target = (10_000, 12_000, 15_000, 18_000, 20_000)[d - 1]
    pot, bet = _pot_and_bet(rng, d)
    if d == 5 and rng.randbelow(2):
        hero_bet = max(HALF, round(pot * steps(rng, F(1, 4), F(1), F(1, 20)) * 2) / F(2))
        raise_to = round(hero_bet * steps(rng, F(5, 2), F(4), F(1, 4)) * 2) / F(2)
        to_call = raise_to - hero_bet
        need = to_call / (pot + 2 * raise_to)
        prompt = (
            f"Pot is {fmt_bb(pot)}. You bet {fmt_bb(hero_bet)}, villain raises to "
            f"{fmt_bb(raise_to)}. What equity do you need to call?"
        )
        expl = (
            f"Call {fmt_bb(to_call)} to win a final pot of {fmt_bb(pot + 2 * raise_to)}: "
            f"{fmt_num(to_call)} / {fmt_num(pot + 2 * raise_to)} = {pct(need):.1f}%."
        )
        facts: Facts = (
            ("Pot", fmt_bb(pot)),
            ("Your bet", fmt_bb(hero_bet)),
            ("Raise to", fmt_bb(raise_to)),
        )
    else:
        need = bet / (pot + 2 * bet)
        prompt = (
            f"Pot is {fmt_bb(pot)}. Villain bets {fmt_bb(bet)}. What equity do you need to call?"
        )
        expl = (
            f"Call {fmt_bb(bet)} to win a final pot of {fmt_bb(pot + 2 * bet)}: "
            f"{fmt_num(bet)} / ({fmt_num(pot)} + 2 x {fmt_num(bet)}) = {pct(need):.1f}%."
        )
        facts = (("Pot", fmt_bb(pot)), ("Villain bets", fmt_bb(bet)))
    return Question("pot_odds", d, seed, prompt, "pct", pct(need), 1, 0.5, 100, expl, target, facts)


def mdf(rng: HashRng, d: int, seed: int) -> Question:
    target = (8_000, 10_000, 12_000, 15_000, 18_000)[d - 1]
    pot, bet = _pot_and_bet(rng, d)
    if d >= 2 and rng.randbelow(2):
        val = bet / (pot + bet)
        prompt = (
            f"You bet {fmt_bb(bet)} into {fmt_bb(pot)} as a pure bluff. How often must villain "
            f"fold for it to break even (alpha)?"
        )
        expl = (
            f"alpha = bet / (pot + bet) = {fmt_num(bet)} / {fmt_num(pot + bet)} = {pct(val):.1f}%."
        )
        facts: Facts = (("Pot", fmt_bb(pot)), ("Your bet", fmt_bb(bet)))
    else:
        val = pot / (pot + bet)
        prompt = (
            f"Villain bets {fmt_bb(bet)} into {fmt_bb(pot)}. What is your minimum defense "
            f"frequency (MDF)?"
        )
        expl = f"MDF = pot / (pot + bet) = {fmt_num(pot)} / {fmt_num(pot + bet)} = {pct(val):.1f}%."
        facts = (("Pot", fmt_bb(pot)), ("Villain bets", fmt_bb(bet)))
    return Question("mdf", d, seed, prompt, "pct", pct(val), 1, 0.5, 100, expl, target, facts)


def bluff_ratio(rng: HashRng, d: int, seed: int) -> Question:
    target = (10_000, 12_000, 15_000, 18_000, 20_000)[d - 1]
    pot, bet = _pot_and_bet(rng, d)
    share = bet / (pot + 2 * bet)
    facts = (("Pot", fmt_bb(pot)), ("River bet", fmt_bb(bet)))
    if d >= 4 and rng.randbelow(2):
        value = 4 * (1 + rng.randbelow(8))
        bluffs = value * bet / (pot + bet)
        prompt = (
            f"River: you bet {fmt_bb(bet)} into {fmt_bb(pot)} with a polarized range holding "
            f"{value} value combos. How many bluff combos make villain indifferent to calling?"
        )
        expl = (
            f"Bluffs : value = bet : (pot + bet) = {fmt_num(bet)} : {fmt_num(pot + bet)}, "
            f"so {value} x {fmt_num(bet)} / {fmt_num(pot + bet)} = {float(bluffs):.2f} combos."
        )
        return Question(
            "bluff_ratio",
            d,
            seed,
            prompt,
            "combos",
            float(bluffs),
            1,
            0.5,
            float(bluffs),
            expl,
            target,
            (*facts, ("Value combos", str(value))),
        )
    prompt = (
        f"River: you bet {fmt_bb(bet)} into {fmt_bb(pot)} with a polarized range. What share "
        f"of your betting range should be bluffs to make villain indifferent?"
    )
    expl = (
        f"Bluff share = villain's pot odds = bet / (pot + 2 x bet) = {fmt_num(bet)} / "
        f"{fmt_num(pot + 2 * bet)} = {pct(share):.1f}%."
    )
    return Question(
        "bluff_ratio", d, seed, prompt, "pct", pct(share), 1, 0.5, 100, expl, target, facts
    )


def ev(rng: HashRng, d: int, seed: int) -> Question:
    target = (15_000, 20_000, 25_000, 30_000, 35_000)[d - 1]
    pot, bet = _pot_and_bet(rng, d)
    if d >= 3 and rng.randbelow(2):
        fold = steps(rng, F(1, 10), F(9, 10), F(1, 20) if d < 5 else F(1, 100))
        val = fold * pot - (1 - fold) * bet
        prompt = (
            f"You bet {fmt_bb(bet)} into {fmt_bb(pot)} with a pure bluff (0% equity when "
            f"called). Villain folds {pct(fold):.0f}% of the time. What is the EV of betting?"
        )
        expl = (
            f"EV = fold% x pot - call% x bet = {fmt_num(fold)} x {fmt_num(pot)} - "
            f"{fmt_num(1 - fold)} x {fmt_num(bet)} = {float(val):+.2f} bb."
        )
        facts: Facts = (
            ("Pot", fmt_bb(pot)),
            ("Your bet", fmt_bb(bet)),
            ("Fold %", f"{pct(fold):.0f}%"),
        )
    else:
        eq = steps(rng, F(1, 10), F(7, 10), F(1, 20) if d < 4 else F(1, 100))
        total = pot + bet
        val = eq * (total + bet) - bet
        prompt = (
            f"Villain bets {fmt_bb(bet)} into {fmt_bb(pot)}. Your equity when calling is "
            f"{pct(eq):.0f}%. What is the EV of calling (vs folding = 0)?"
        )
        expl = (
            f"EV = equity x final pot - call = {fmt_num(eq)} x {fmt_num(total + bet)} - "
            f"{fmt_num(bet)} = {float(val):+.2f} bb."
        )
        facts = (
            ("Pot", fmt_bb(pot)),
            ("Villain bets", fmt_bb(bet)),
            ("Equity", f"{pct(eq):.0f}%"),
        )
    return Question(
        "ev", d, seed, prompt, "bb", float(val), 2, 0.1, float(pot + bet), expl, target, facts
    )


def _blind(i: int) -> F:
    return {4: HALF, 5: F(1)}.get(i, F(0))


def spr(rng: HashRng, d: int, seed: int) -> Question:
    """SPR on the flop after a heads-up preflop line."""
    target = (12_000, 15_000, 20_000, 25_000, 30_000)[d - 1]
    stack = F(100) if d <= 3 else steps(rng, F(40), F(200), F(5))
    if d == 1:
        opener, caller = 3, 5
        level = 1
    else:
        opener = rng.randbelow(5)  # UTG..SB
        caller = opener + 1 + rng.randbelow(5 - opener)
        level = 1 if d == 2 else (2 if d in (3, 4) else choice(rng, [2, 3]))
    open_to = F(5, 2) if d == 1 else choice(rng, [F(2), F(9, 4), F(5, 2), F(3)])
    if opener == 4:
        open_to = F(3)
    sizes = [open_to]
    caller_ip = caller < 4 or opener == 4  # blinds 3-bet out of position, except BB vs SB
    if level >= 2:
        sizes.append(
            round(
                open_to
                * choice(rng, [F(3), F(7, 2), F(4)] if caller_ip else [F(4), F(9, 2), F(5)])
                * 2
            )
            / F(2)
        )
    if level >= 3:
        sizes.append(round(sizes[-1] * choice(rng, [F(11, 5), F(12, 5), F(5, 2)]) * 2) / F(2))
    invested = sizes[-1]
    stack = max(stack, invested + 10)
    dead = sum(_blind(i) for i in (4, 5) if i not in (opener, caller))
    pot = 2 * invested + dead
    behind = stack - invested
    val = behind / pot

    on, cn = POSITIONS[opener], POSITIONS[caller]
    line = [f"{on} opens to {fmt_bb(sizes[0])}"]
    if level == 1:
        line.append(f"{cn} calls")
    else:
        line.append(f"{cn} 3-bets to {fmt_bb(sizes[1])}")
        if level == 2:
            line.append(f"{on} calls")
        else:
            line.append(f"{on} 4-bets to {fmt_bb(sizes[2])}")
            line.append(f"{cn} calls")
    line_s = ", ".join(line)
    prompt = (
        f"{fmt_num(stack)} bb effective. {line_s}; everyone else folds. "
        "What is the SPR on the flop?"
    )
    expl = (
        f"Each player put in {fmt_bb(invested)}; dead blinds {fmt_bb(dead)}. Pot = "
        f"{fmt_bb(pot)}, behind = {fmt_bb(behind)}. SPR = {fmt_num(behind)} / {fmt_num(pot)} "
        f"= {float(val):.2f}."
    )
    facts = (("Effective stack", fmt_bb(stack)), ("Action", line_s))
    return Question(
        "spr", d, seed, prompt, "ratio", float(val), 2, 0.1, float(val), expl, target, facts
    )
