"""Arithmetic drills: pot odds, MDF/alpha, bluff ratio, EV, SPR."""

from __future__ import annotations

from fractions import Fraction as F

from gto.drills.base import Question, choice, fmt_bb, fmt_num, pct, steps
from gto.drills.coach import ALPHA_TABLE, MDF_TABLE, POT_ODDS_TABLE, size_name, spr_bucket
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


POT_ODDS_USE = (
    "Use it every time you face a bet: call only if your equity against villain's whole "
    "betting range (value bets and bluffs, not just the hands that beat you) is above this "
    "line. On the river that is the whole story. On earlier streets, implied odds (what you "
    "win later when you hit) lower the bar, while playing out of position or with a hand "
    "that is often dominated raises it."
)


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
        notice = (
            f"Your {fmt_bb(hero_bet)} is already in the pot and is sunk: only the extra "
            f"{fmt_bb(to_call)} you add, against the final pot of {fmt_bb(pot + 2 * raise_to)}, "
            "matters. That is why calling a raise usually needs less equity than calling a "
            "fresh bet of the same total size."
        )
        takeaway = (
            POT_ODDS_USE + " When you are raised, villain's range is usually much stronger "
            "than their betting range, so fewer of your hands clear the line even though the "
            "price looks good."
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
        f = bet / pot
        notice = (
            f"Villain made {size_name(bet, pot)} (bet / pot = {float(f):.2f}). Required equity "
            f"is f / (1 + 2f) = {pct(need):.1f}%. {POT_ODDS_TABLE}"
        )
        takeaway = POT_ODDS_USE
    return Question(
        "pot_odds",
        d,
        seed,
        prompt,
        "pct",
        pct(need),
        1,
        0.5,
        100,
        expl,
        target,
        facts,
        notice=notice,
        takeaway=takeaway,
    )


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
        notice = (
            f"You made {size_name(bet, pot)}. Alpha = bet / (pot + bet) = {pct(val):.1f}%, the "
            f"mirror image of villain's MDF ({100 - pct(val):.1f}%). {ALPHA_TABLE}"
        )
        takeaway = (
            "Use alpha when deciding whether to bluff: estimate how often this villain folds "
            f"to this size. If you think they fold more than {pct(val):.0f}%, a pure bluff "
            "profits even with no equity; a semi-bluff (a draw) needs to work even less often. "
            "Bigger sizes need more folds, so use the smallest size that still gets them."
        )
    else:
        val = pot / (pot + bet)
        prompt = (
            f"Villain bets {fmt_bb(bet)} into {fmt_bb(pot)}. What is your minimum defense "
            f"frequency (MDF)?"
        )
        expl = f"MDF = pot / (pot + bet) = {fmt_num(pot)} / {fmt_num(pot + bet)} = {pct(val):.1f}%."
        facts = (("Pot", fmt_bb(pot)), ("Villain bets", fmt_bb(bet)))
        notice = (
            f"Villain made {size_name(bet, pot)}. MDF = pot / (pot + bet) = {pct(val):.1f}%: "
            f"bigger bets let you fold more. {MDF_TABLE}"
        )
        takeaway = (
            "MDF is a whole-range number for when you are defending: if you fold more than "
            f"{100 - pct(val):.0f}% of your range here, villain profits by betting any two cards. "
            "Use it to check how much of your range continues (calls plus raises), then fill "
            "that with your best bluff-catchers (hands that block villain's value and don't block "
            "their bluffs). It is not a rule for one hand: a single hand calls when its equity "
            "beats the pot odds. Fold more than MDF says against players who rarely bluff at "
            "this size, which is most players with big bets."
        )
    return Question(
        "mdf",
        d,
        seed,
        prompt,
        "pct",
        pct(val),
        1,
        0.5,
        100,
        expl,
        target,
        facts,
        notice=notice,
        takeaway=takeaway,
    )


BLUFF_USE = (
    "Use it when building a river betting range: count your value hands first, then add "
    "bluffs up to this proportion, choosing bluffs that block villain's calling hands and "
    "have no showdown value. Bigger bets allow more bluffs but need stronger value. As the "
    "caller, flip it: if you think villain bluffs less than this at this size, fold your "
    "bluff-catchers more; if more, call wider."
)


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
            notice=(
                f"You made {size_name(bet, pot)}. Bluffs per value combo = bet / (pot + bet) = "
                f"{float(bet / (pot + bet)):.2f}, so {value} value combos support "
                f"{float(bluffs):.1f} bluffs. Equivalently, bluffs should be {pct(share):.1f}% "
                "of the betting range: exactly villain's pot odds."
            ),
            takeaway=BLUFF_USE,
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
        "bluff_ratio",
        d,
        seed,
        prompt,
        "pct",
        pct(share),
        1,
        0.5,
        100,
        expl,
        target,
        facts,
        notice=(
            f"You made {size_name(bet, pot)}. Villain needs {pct(share):.1f}% equity to call, "
            "and a balanced polarized range gives them exactly that: the bluff share equals "
            f"villain's pot odds. {POT_ODDS_TABLE}"
        ),
        takeaway=BLUFF_USE,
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
        alpha = bet / (pot + bet)
        notice = (
            f"The bluff breaks even when villain folds alpha = bet / (pot + bet) = "
            f"{pct(alpha):.1f}% of the time. Villain folds {pct(fold):.0f}%, so it "
            f"{'profits' if val > 0 else 'loses'}. Shortcut: EV = (fold% - alpha) x "
            f"(pot + bet) = ({pct(fold):.0f}% - {pct(alpha):.1f}%) x {fmt_num(pot + bet)}."
        )
        takeaway = (
            "Use this when a hand cannot win at showdown: checking is worth about 0, so bluff "
            "when villain's fold rate beats alpha. The gap times the pot tells you how much the "
            "decision is worth. Hands with some equity when called (semi-bluffs) profit at "
            "lower fold rates."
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
        need = bet / (pot + 2 * bet)
        notice = (
            f"First compare equity with pot odds: you need {pct(need):.1f}% and have "
            f"{pct(eq):.0f}%, so the call is {'+EV' if val > 0 else '-EV'}. Shortcut: EV = "
            f"(equity - required) x final pot = ({pct(eq):.0f}% - {pct(need):.1f}%) x "
            f"{fmt_num(pot + 2 * bet)}."
        )
        takeaway = (
            "Pot odds answer 'can I call?'; EV answers 'how much does it matter?'. This "
            "trainer grades decisions by EV loss in bb, so a call with equity near the line is "
            "a small mistake either way, while folding a big equity edge is expensive. This EV "
            "covers only the current street: draws also earn implied odds, and your real equity "
            "is against villain's range, not one hand."
        )
    return Question(
        "ev",
        d,
        seed,
        prompt,
        "bb",
        float(val),
        2,
        0.1,
        float(pot + bet),
        expl,
        target,
        facts,
        notice=notice,
        takeaway=takeaway,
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
    label, meaning = spr_bucket(float(val))
    pot_type = {1: "single-raised", 2: "3-bet", 3: "4-bet"}[level]
    notice = (
        f"This {pot_type} pot leaves an SPR of {float(val):.1f}, which is {label}: {meaning} "
        "Each extra preflop raise shrinks the SPR sharply."
    )
    takeaway = (
        "Use SPR to plan before the flop: it tells you which hands can happily get all-in and "
        "which should keep the pot small. Low-SPR pots (3-bet and 4-bet pots) reward big pairs "
        "and top pair; deep single-raised pots reward hands that make the nuts (sets, suited "
        "connectors). Rough commitment guide: under 4, top pair is enough; 4-8, two pair or "
        "better; above 10, you usually need a very strong hand to stack off."
    )
    return Question(
        "spr",
        d,
        seed,
        prompt,
        "ratio",
        float(val),
        2,
        0.1,
        float(val),
        expl,
        target,
        facts,
        notice=notice,
        takeaway=takeaway,
    )
