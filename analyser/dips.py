"""Is a fall in the price just a dip? Compares it with index funds for the sector and the whole market.

Tune the cut-offs below. They work on whole percentages, like the ones shown, so you can check a result by eye.
"""
from bisect import bisect_right
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import pairwise

from .prices import MAX_AGE
from .scorecard import next_quarter, percent_change, results_due

WINDOW = timedelta(weeks=13)  # how far back to look for the high
DIP = 10  # % below that high
SHARP_WEEK, SHARP_DIP = 8, 8  # or this far below it, after falling this much in a single RECENT week
RECENT = timedelta(weeks=4)
INDEX_SHARE, MAX_GAP = 0.5, 10  # an index explains a fall if it fell at least half as much, and under 10 points less
RALLY = 10  # % rise over WINDOW
ODD_FALL, ODD_RISE = 30, 50  # % in a week: may be a bonus, split or demerger that the prices don't allow for


@dataclass(frozen=True)
class Move:
    start: date
    end: date
    percent: int


@dataclass
class Dip:
    facts: str
    cause: str = ""  # "market", "sector", "own" or "unclear"; empty if there's no dip or it can't be judged
    why: str = ""  # a sentence on an "own" or "unclear" cause
    sharp_fall: bool = False  # a recent one that no index explains, which holds back a "Buy"
    rally: int = 0  # % rise over WINDOW, if it's at least RALLY


def _moves(weeks):
    return [Move(a.day, b.day, percent_change(a.adjusted, b.adjusted)) for a, b in pairwise(weeks)]


def _odd(moves):
    return [move for move in moves if not -ODD_FALL < move.percent < ODD_RISE]


def _highest(weeks):
    return max(weeks, key=lambda week: week.adjusted)


def last_year(weeks):
    """The weeks of the last year, or [] if the price moved so much in one that it may have been a bonus or split."""
    year = [week for week in weeks if week.day >= weeks[-1].day - timedelta(weeks=52)]
    return [] if _odd(_moves(year)) else year


def _below_highs(weeks, high):
    """How far the latest price is below `high`, its 3-month high, and below its one-year high if that's higher."""
    latest = weeks[-1]
    digits = 0 if latest.close >= 100 else 2
    text = f"₹{latest.close:,.{digits}f} on {latest.day:%d %b} is "
    fall = percent_change(high.adjusted, latest.adjusted)
    text += f"{-fall}% below its 3-month high ({high.day:%d %b})" if fall else "at its 3-month high"
    year = last_year(weeks)
    top = _highest(year) if year and len(year) < len(weeks) else high
    if top.adjusted > high.adjusted:
        text += f" and {-percent_change(top.adjusted, latest.adjusted)}% below its one-year high ({top.day:%d %b})"
    return text


def _change(fund, move):
    """The fund's % change over the days of `move`, or None if it has no prices for them (yet)."""
    def level(day):
        i = bisect_right(fund, day, key=lambda price: price[0])
        return fund[i - 1][1] if i and day - fund[i - 1][0] <= MAX_AGE else None

    before, after = level(move.start), level(move.end)
    return None if None in (before, after) or fund[-1][0] < move.end else percent_change(before, after)


def _explains(change, move):
    return change <= INDEX_SHARE * move.percent and change - move.percent < MAX_GAP


def find(weeks, indexes):
    """`weeks` come from prices.read_stock. `indexes` are (name, prices from prices.read_fund).

    The sector comes first in `indexes`, if a fund tracks it, and the whole market last.
    """
    latest = weeks[-1]
    start, recent = latest.day - WINDOW, latest.day - RECENT
    if weeks[0].day > start:
        return Dip(f"can't say, because prices only go back to {weeks[0].day:%d %b %Y}")
    window = [week for week in weeks if week.day >= start]
    moves = _moves(window)
    if odd := _odd(moves):
        return Dip(f"can't say, because the price moved {odd[-1].percent:+d}% in the week to {odd[-1].end:%d %b}. "
                   "Check whether that was a bonus, split or demerger, or real news",
                   sharp_fall=any(move.percent < 0 and move.end > recent for move in odd))

    high = _highest(window)
    fall = Move(high.day, latest.day, percent_change(high.adjusted, latest.adjusted))
    sharp = [move for move in moves if move.start >= high.day and move.percent <= -SHARP_WEEK]
    just_fell = any(move.end > recent for move in sharp)
    facts = _below_highs(weeks, high)
    if fall.percent > -(SHARP_DIP if just_fell else DIP):
        rise = percent_change(window[0].adjusted, latest.adjusted)
        return Dip(f"none: {facts}", rally=rise if rise >= RALLY else 0)

    falls = [fall, *sharp]
    changes = {name: [_change(fund, move) for move in falls] for name, fund in indexes}
    changes = {name: values for name, values in changes.items() if None not in values}
    if not changes:
        late = any(fund and fund[-1][0] < latest.day for _, fund in indexes)
        why = (f"Index-fund prices for {latest.day:%d %b} aren't out yet, so check again tomorrow morning." if late
               else "There are no index-fund prices to compare it with.")
        return Dip(facts, "unclear", why, just_fell)

    facts += f". Since {high.day:%d %b}: " + ", ".join(
        f"{name} {values[0]:+d}%" if values[0] else f"{name} 0%" for name, values in changes.items())
    market, closest = indexes[-1][0], next(iter(changes))
    shared = [name for name, values in changes.items() if all(map(_explains, values, falls))]
    if closest in shared:
        return Dip(facts, "market" if market in shared else "sector")

    alone = [pair for pair in zip(sharp, changes[closest][1:]) if not _explains(pair[1], pair[0])]
    move, change = min(alone, key=lambda pair: pair[0].percent, default=(fall, changes[closest][0]))
    did = f"rose {change}%" if change > 0 else f"fell only {-change}%" if change else "was flat"
    about = "the company or its sector" if closest == market else "the company"
    if alone:
        why = (f"It fell {-move.percent}% in the week to {move.end:%d %b} while {closest} {did}, "
               f"so look for news about {about} from that week.")
    else:
        why = (f"It has fallen {-move.percent}% since {move.start:%d %b} while {closest} {did}, "
               f"so look for news about {about}.")
    return Dip(facts, "own", why, any(move.end > recent for move, _ in alone))


def message(company, result, check, dip, serious_news=False):
    """Lines saying what to make of the price, or [] if there's nothing to add to the call.

    `result` is a scorecard.Result and `check` a redflags.Check. `dip` and `company` can be None.
    """
    if result.watch in ("No call", "Not rated"):
        return [dip.why] if dip and dip.why else []
    strong, expensive = result.business == "Strong", result.price == "Expensive"
    if not dip or not dip.cause:
        if strong and expensive and not check.flags:
            return ["Good company, pricey stock. Don't chase it."]
        if result.business == "Weak" and dip and dip.rally:
            return [f"Up {dip.rally}% in 3 months, but the business doesn't back this rally."]
        return []
    if result.business == "Weak":
        return ["Weak business and a falling price. Avoid it, or consider selling."]

    down = {"market": "the whole market is down", "sector": "its whole sector is down"}.get(dip.cause)
    if not strong:
        lines = ["Average business, so don't count on this being just a dip."]
    elif check.flags:
        lines = ["Strong business, but read the red flags below before you treat this as just a dip."]
    elif dip.cause == "own":
        lines = ["Strong so far, but look into this before you buy more."]
    elif not down:
        lines = ["Strong business, but this can't tell whether it's just a dip."]
    elif check.unchecked:
        lines = [f"Strong business, and {down}, so this is probably just a dip. "
                 "Finish the red-flag checks below before you rely on that."]
    elif serious_news:
        lines = [f"Strong business, and {down}, so this is probably just a dip, "
                 "unless the serious news below says otherwise."]
    elif result.weaker_quarter:
        lines = [f"Strong business, and {down}, so this is probably just a dip, but look at its latest quarter first."]
    elif dip.cause == "market":
        lines = [f"Strong company, just a dip. The fundamentals are strong, {down} and no red flags were found, "
                 "so don't worry."]
    else:
        lines = [f"Strong company, and {down}, not just this stock. No red flags were found, "
                 "but check whether the sector's problem will last."]
    if dip.why:
        lines.append(dip.why)
    if strong and result.weaker_quarter:
        lines.append("Its latest quarter was weaker than the same one a year earlier (see below).")
    if strong and expensive:
        lines.append("It's still expensive, so wait before you buy more.")
    if strong and down and not check.flags:
        end = next_quarter(company.quarters[-1])
        lines.append(f"Rethink if the {end:%B}-quarter results (due by {results_due(end):%d %b %Y}) "
                     f"show profit falling{' again' if result.weaker_quarter else ''}.")
    return lines
