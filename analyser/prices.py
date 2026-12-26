"""Daily prices: stocks from Alpha Vantage, and index funds from mfapi.in to compare them with.

Both are free. Replies are saved in data/prices, and only `_fetch` uses the network.
"""
import csv
import io
import json
import re
import time
from bisect import bisect_right
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from http.client import HTTPException
from itertools import pairwise
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .files import save

MAX_AGE = timedelta(days=7)
FUND_HISTORY = timedelta(days=120)  # reaches back past a stock's 13-week high, even with week-old prices
UNIT_SPLIT = 0.25  # a fund that moves more than this in a day has split its units
UNREADABLE = (LookupError, TypeError, ValueError)  # what the parsers raise for a reply they can't use


@dataclass(frozen=True)
class Week:
    day: date  # the week's last trading day, or the latest one so far
    close: float
    adjusted: float  # for dividends, bonuses and splits


def read_key(path):
    """The saved key, or None. Drops the byte marks and line breaks that editors and PowerShell add."""
    return re.sub(rb"[^A-Za-z0-9]", b"", path.read_bytes()).decode() or None if path.exists() else None


def parse_stock(text):
    """Weekly prices, oldest first."""
    weeks = [Week(date.fromisoformat(row["timestamp"]), float(row["close"]), float(row["adjusted close"]))
             for row in csv.DictReader(io.StringIO(text))]
    weeks = sorted((week for week in weeks if week.close > 0 and week.adjusted > 0), key=lambda week: week.day)
    if not weeks:
        raise ValueError("no prices")
    return weeks


def parse_fund(text):
    """[(day, level)], oldest first. Levels start at 1 and ignore unit splits, which would look like a crash."""
    rows = sorted((datetime.strptime(row["date"], "%d-%m-%Y").date(), float(row["nav"]))
                  for row in json.loads(text)["data"] if float(row["nav"]) > 0)
    levels = [(rows[0][0], 1.0)]
    for (_, before), (day, after) in pairwise(rows):
        change = after / before
        levels.append((day, levels[-1][1] * (change if abs(change - 1) <= UNIT_SPLIT else 1)))
    return levels


def _read(path, parse):
    try:
        return parse(path.read_text(encoding="utf-8"))
    except (OSError, *UNREADABLE):
        return []


def read_stock(folder, symbol, today=None):
    """Saved prices from parse_stock, or [] if there are none, or with `today` none from the last MAX_AGE."""
    weeks = _read(folder / f"{symbol}.csv", parse_stock)
    return weeks if weeks and (today is None or today - weeks[-1].day <= MAX_AGE) else []


def read_fund(folder, code):
    """Saved prices from parse_fund, or [] if there aren't any."""
    return _read(folder / f"{code}.json", parse_fund)


def fund_growth(fund, start, end):
    """Its level on `end` divided by the one on `start`, or None if it has no prices for them (yet)."""
    def level(day):
        i = bisect_right(fund, day, key=lambda price: price[0])
        return fund[i - 1][1] if i and day - fund[i - 1][0] <= MAX_AGE else None

    before, after = level(start), level(end)
    return None if None in (before, after) or fund[-1][0] < end else after / before


def _fetch(url):
    with urlopen(Request(url, headers={"User-Agent": "stock-analyser (personal use)"}), timeout=30) as reply:
        return reply.read().decode("utf-8")


def _update_stocks(folder, symbols, key, problems):
    for number, symbol in enumerate(symbols):
        time.sleep(1.5 if number else 0)  # a free key allows one request a second
        text = _fetch("https://www.alphavantage.co/query?" + urlencode({
            "function": "TIME_SERIES_WEEKLY_ADJUSTED", "symbol": f"{symbol}.BSE", "datatype": "csv", "apikey": key}))
        if text.startswith("timestamp,"):
            try:
                parse_stock(text)
            except UNREADABLE:
                problems.append(f"{symbol}: couldn't read the prices Alpha Vantage sent.")
                continue
            save(folder / f"{symbol}.csv", text)
        elif "Error Message" in text and "apikey" not in text or text.strip() in ("", "{}"):
            problems.append(f"{symbol}: Alpha Vantage has no BSE prices for it.")
            (folder / f"{symbol}.csv").touch()  # so it isn't asked again today
        else:  # a wrong key, or over the free limit
            reply = " ".join(re.sub(r'[{}"]', "", text).split())
            problems.append(f"No new prices for {', '.join(symbols[number:])}. Alpha Vantage replied: {reply[:250]}")
            return


def _update_funds(folder, codes, start, problems):
    for number, code in enumerate(codes):
        time.sleep(0.6 if number else 0)
        text = _fetch(f"https://api.mfapi.in/mf/{code}?startDate={start}")
        try:
            parse_fund(text)
        except UNREADABLE:
            problems.append(f"mfapi.in sent no prices for index fund {code}.")
            continue
        save(folder / f"{code}.json", text)


def update(folder, symbols, funds, key, today, first_result):
    """Download whatever wasn't already saved today. Returns a line for each problem; older files stay in use.

    `first_result` is the day of your oldest result, which the funds' prices have to go back to for the track record.
    """
    folder.mkdir(exist_ok=True)
    fund_start = min(today - FUND_HISTORY, first_result - MAX_AGE)

    def saved(name):
        path = folder / name
        return date.fromtimestamp(path.stat().st_mtime) if path.exists() else date.min

    # Oldest first, so that a list longer than the daily limit is refreshed in turn.
    stocks = sorted((s for s in symbols if saved(f"{s}.csv") < today), key=lambda s: saved(f"{s}.csv"))
    codes = [code for code in funds if saved(f"{code}.json") < today]
    if stocks:
        print(f"Getting prices for {', '.join(stocks)}...", flush=True)
    problems = []
    for site, download in (("Alpha Vantage", lambda: _update_stocks(folder, stocks, key, problems)),
                           ("mfapi.in", lambda: _update_funds(folder, codes, fund_start, problems))):
        try:
            download()
        except (OSError, HTTPException, UnicodeDecodeError) as error:
            problems.append(f"Couldn't get new prices from {site} ({error}).")
    return [problem.replace(key, "<your key>") for problem in problems]
