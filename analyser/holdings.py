"""The shares you own: how many, what you paid for them, and what they're worth now.

They come from your broker's holdings file, or you type them on the stock's page. They're only kept in the data folder.
"""
import json
import re
from collections import defaultdict
from datetime import date
from typing import NamedTuple

from .files import save
from .scorecard import MIN_CHANGE, percent_change
from .xlsx import read_sheet, sheet_names

FILE = "holdings.json"
TYPED = "typed"  # what you typed is kept under this name, next to what each broker's file said
ISIN = re.compile(r"IN[A-Z0-9]{9}\d")

# Titles in each broker's file: the name, its ISIN, the average price you paid, the latest price, and the numbers of
# shares to add up. Zerodha doesn't count pledged shares as available, though they're still yours.
BROKERS = {
    "Groww": ("stock name", "isin", "average buy price", "closing price", "quantity"),
    "Zerodha": ("symbol", "isin", "average price", "previous closing price", "quantity available",
                "quantity discrepant", "quantity pledged (margin)", "quantity pledged (loan)"),
}


class Holding(NamedTuple):
    shares: float
    average: float | None = None  # what you paid for each
    close: float | None = None  # the price when you entered them
    where: str = ""  # that price is from, like "in your broker's file"


class Source(NamedTuple):
    day: str  # when it was saved, like "2026-12-24"
    held: dict  # symbol -> Holding
    left_out: list  # names of what else is in the file, like funds


class Worth(NamedTuple):
    """Whatever isn't known is None."""
    price: float | None = None
    where: str = ""  # the price is from, like "on 24 Dec"
    value: float | None = None
    gain: float | None = None  # below 0 for a loss
    percent: int | None = None


def number(value):
    """A price or a number of shares. None if it's 0, empty or something else."""
    try:
        amount = float(str(value).replace(",", ""))
    except ValueError:
        return None
    return amount if 0 < amount < 1e12 else None


def read_file(file):
    """(broker, [(name, ISIN, Holding)]) from a broker's holdings file, or None if it's another kind of workbook."""
    for sheet in sheet_names(file):
        table = defaultdict(dict)
        for (row, column), value in sorted(read_sheet(file, sheet).items()):
            table[row][column] = value
        rows = iter(table.values())
        for titles in rows:
            columns = {" ".join(str(title).lower().split()): column for column, title in titles.items()}
            for broker, wanted in BROKERS.items():
                if columns.keys() >= {*wanted}:
                    return broker, list(_holdings(rows, [columns[title] for title in wanted]))
    return None


def _holdings(rows, columns):
    for row in rows:
        name, isin, average, close, *counts = (row.get(column) for column in columns)
        shares, isin = sum(number(count) or 0 for count in counts), str(isin).strip()
        if shares and ISIN.fullmatch(isin):  # there are totals and notes below the holdings
            yield str(name).strip(), isin, Holding(shares, number(average), number(close), "in your broker's file")


def read(data):
    """{broker or TYPED: Source}, the one you saved last at the end."""
    try:
        saved = json.loads((data / FILE).read_text(encoding="utf-8"))
        return {name: Source(day, {symbol: Holding(*holding) for symbol, holding in held.items()}, left_out)
                for name, (day, held, left_out) in saved.items()}
    except (OSError, AttributeError, TypeError, ValueError):
        return {}


def owned(sources):
    """{symbol: Holding}, with your shares at all brokers added up."""
    held = {}
    for source in sources.values():
        for symbol, holding in source.held.items():
            held[symbol] = add(held.get(symbol), holding)
    return held


def add(first, second):
    """Two holdings of the same company as one. `second` is the newer one, and `first` may be None."""
    if not first:
        return second
    shares = first.shares + second.shares
    average = None
    if first.average and second.average:
        average = (first.shares * first.average + second.shares * second.average) / shares
    return (second if second.close else first)._replace(shares=shares, average=average)


def save_broker(data, broker, held, left_out, day):
    """Replaces what this broker's file said before, and what you typed for the same stocks."""
    sources = read(data)
    sources.pop(broker, None)
    if TYPED in sources:
        sources[TYPED] = _without(sources[TYPED], held)
    save(data / FILE, json.dumps(sources | {broker: Source(str(day), held, left_out)}, indent=1))


def save_typed(data, symbol, shares, average, day, close=None):
    """Replaces all that was known about your shares of one company. Both are empty if you own none.

    `close` is the latest price, if it's known.
    """
    typed = Holding(number(shares), number(average), close, "when you typed them")
    if (shares or average) and not typed.shares:
        raise ValueError("the number of shares has to be more than 0")
    if average and not typed.average:
        raise ValueError("the average price has to be more than 0. Leave it empty if you don't know it")
    sources = {name: _without(source, {symbol}) for name, source in read(data).items()}
    if typed.shares:
        before = sources.pop(TYPED, Source("", {}, []))
        sources[TYPED] = Source(str(day), before.held | {symbol: typed}, [])
    save(data / FILE, json.dumps(sources, indent=1))


def forget(data, symbol):
    if symbol in owned(read(data)):
        save_typed(data, symbol, "", "", date.today())


def _without(source, symbols):
    return source._replace(held={symbol: holding for symbol, holding in source.held.items() if symbol not in symbols})


def calls(symbol, held):
    """[(label, the report.Report field with the call)] for the calls that matter. If you've entered none of your
    shares, those are both."""
    if not held:
        return [("If you own it", "own"), ("If you're watching", "watch")]
    return [("You own it", "own")] if symbol in held else [("You're watching", "watch")]


def latest_price(result, holding=None):
    """(price, where it's from). `result` is the stock's latest report.Report, if there is one."""
    if result and result.close:
        return result.close, f"on {date.fromisoformat(result.close_day):%d %b}"
    if holding and holding.close:
        return holding.close, holding.where
    if result and result.export_price:
        return result.export_price, "in its Screener export"
    return None, ""


def outdated(holding, result):
    """Why the number of shares may be wrong by now, or "". A bonus or a split gives you more, at a lower price."""
    if not (result and result.close and holding.close) or result.close > MIN_CHANGE * holding.close:
        return ""
    return (f"The price was {rupees(holding.close, 2)} {holding.where} and is {rupees(result.close, 2)} now, so enter "
            "your shares again in case there was a bonus or a split.")


def worth(holding, result):
    price, where = latest_price(result, holding)
    if not price or outdated(holding, result):
        return Worth()
    value = holding.shares * price
    if not holding.average:
        return Worth(price, where, value)
    return Worth(price, where, value, value - holding.shares * holding.average, percent_change(holding.average, price))


def rupees(amount, digits=0):
    """\u20b91,23,456 for 123456."""
    return f"{'-' if round(amount, digits) < 0 else ''}\u20b9{_grouped(abs(amount), digits)}"


def _grouped(amount, digits):
    whole, point, rest = f"{amount:.{digits}f}".partition(".")
    if len(whole) > 3:
        whole = re.sub(r"(?<=\d)(?=(\d\d)+$)", ",", whole[:-3]) + "," + whole[-3:]
    return whole + point + rest


def count(shares):
    """Like "1,250 shares"."""
    return f"{_grouped(shares, 0 if shares == int(shares) else 3)} share{'' if shares == 1 else 's'}"


def compare(gain, percent):
    """Like "\u20b97,746 (13%) more than you paid"."""
    if round(gain) == 0:
        return "what you paid"
    return f"{rupees(abs(gain))} ({abs(percent)}%) {'more' if gain > 0 else 'less'} than you paid"


def describe(holding, result):
    now = worth(holding, result)
    text = f"You own {count(holding.shares)}"
    if holding.average:
        text += f", bought at {rupees(holding.average, 2)} on average"
    if not now.value:
        return f"{text}. {outdated(holding, result) or "The price isn't known yet."}"
    text += f". At {rupees(now.price, 2)} {now.where}, that's worth {rupees(now.value)}"
    return f"{text}, which is {compare(now.gain, now.percent)}." if holding.average else f"{text}."


def summary(held, results):
    """What they're worth together. `results` has the latest report.Report of each symbol, if there is one."""
    each = [worth(holding, results.get(symbol)) for symbol, holding in held.items()]
    priced = [now for now in each if now.value]
    known = [now for now in priced if now.gain is not None]
    if not priced:
        return "What they're worth isn't known yet."
    text = f"They're worth {rupees(sum(now.value for now in priced))} in all"
    if known:
        value, gain = sum(now.value for now in known), sum(now.gain for now in known)
        compared = compare(gain, percent_change(value - gain, value))
        some = len(priced) - len(known)
        text += f". Without the {some} whose average price isn't known, that's {compared}" if some else (
            f", which is {compared}")
    missing = len(each) - len(priced)
    return f"{text}. Dividends aren't counted" + (
        f", and neither {'is 1 stock' if missing == 1 else f'are {missing} stocks'} whose value isn't known."
        if missing else ".")
