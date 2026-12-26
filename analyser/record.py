"""The track record: how your stocks did while each call stood, next to an index fund over the same weeks.

Prices are weekly, so a call counts from the end of its week. One that changes again before then doesn't count.
"""
from bisect import bisect_right
from dataclasses import dataclass
from datetime import date
from itertools import pairwise

from . import market, prices, report
from .dips import ODD_FALL, ODD_RISE
from .scorecard import percent_change

CALLS = ("Buy", "Wait", "Avoid")


@dataclass
class Line:
    """All the weeks a stock had the same call, even if it had another one in between."""
    symbol: str
    start: date
    name: str = ""
    weeks: int = 0
    stock: float = 1.0  # what 1 rupee became in these weeks, with dividends
    fund: float = 1.0  # the same for the index fund


def read(data):
    """({call: its Lines, the longest first}, [(name, last day, % change) for each week too odd to count])"""
    fund = prices.read_fund(data / "prices", market.INDEX_FUND[market.DEFAULT_INDEX])
    found, odd = {call: [] for call in CALLS}, []
    for symbol in report.past_symbols(data):
        days, lines = report.saved_days(data, symbol)[::-1], {}
        for before, after in pairwise(prices.read_stock(data / "prices", symbol)):
            result = _standing(data, symbol, days, before.day)
            fund_growth = prices.fund_growth(fund, before.day, after.day)
            if not result or result.watch not in CALLS or fund_growth is None:
                continue
            change = percent_change(before.adjusted, after.adjusted)
            if not -ODD_FALL < change < ODD_RISE:
                odd.append((result.name, after.day, change))
                continue
            line = lines.setdefault(result.watch, Line(symbol, before.day))
            line.name = result.name
            line.weeks += 1
            line.stock *= after.adjusted / before.adjusted
            line.fund *= fund_growth
        for call, line in lines.items():
            found[call].append(line)
    return {call: sorted(lines, key=lambda line: -line.weeks) for call, lines in found.items()}, odd


def _standing(data, symbol, days, day):
    """The newest result on `day`, or None if the last check was too long before it. `days` has the oldest first."""
    i = bisect_right(days, str(day))
    if i and day - date.fromisoformat(days[i - 1]) <= prices.MAX_AGE:
        return report.read_report(data, symbol, days[i - 1])
    return None
