"""Checks every stock you track, for the command line and the web page.

Each day's results are kept in data/results. Headlines aren't, because BusinessLine doesn't allow storing its news for
long, so they're looked up again whenever a result is shown. Forum posts aren't either: only the newest are kept.
"""
import csv
import io
import json
from dataclasses import dataclass, field, fields
from datetime import date, timedelta
from itertools import pairwise
from pathlib import Path
from typing import NamedTuple

from . import charts, companies, dips, forum, holdings, market, news, prices, redflags, scorecard
from .banks import read_banks
from .files import save
from .screener import parse_export

MAX_INDEX_AGE = timedelta(days=30)


class Stock(NamedTuple):
    symbol: str
    name: str  # from when it was added, or ""
    export: Path | None


@dataclass
class Report:
    """One stock's result on one day, in plain values that can be saved as JSON."""
    symbol: str
    name: str
    day: str  # like "2026-12-24", and so is close_day
    close: float | None = None
    close_day: str = ""
    export: str = ""  # whose Screener export it's based on, and how recent
    export_price: float | None = None  # on the day you exported it
    business: str = ""
    price: str = ""
    own: str = ""
    watch: str = ""
    held_back: str = ""
    message: list = field(default_factory=list)  # what to make of a fall in the price
    areas: list = field(default_factory=list)  # [name, rating or "", detail]
    price_detail: str = ""
    dip: str = ""
    flags: list = field(default_factory=list)  # [text, link or ""], and so is look
    look: list = field(default_factory=list)
    checked: list = field(default_factory=list)
    unchecked: list = field(default_factory=list)
    serious_news: bool = False
    notes: list = field(default_factory=list)
    years: list = field(default_factory=list)  # this and `charts` come from charts.yearly
    charts: list = field(default_factory=list)
    closes: list = field(default_factory=list)  # the last year's weekly prices, adjusted for dividends, oldest first


class Outcome(NamedTuple):
    reports: list
    index_day: date | None  # of the NSE file with the sector figures
    warnings: list  # files and settings that are missing, old or unreadable
    failed: list  # downloads that didn't work


def read_stocks(data):
    """Every stock with a line in data/stocks.csv or an export in data/screener."""
    names = _read_names(data)
    exports = {path.stem.upper(): path for path in (data / "screener").glob("*.xlsx") if not path.name.startswith("~$")}
    return [Stock(symbol, names.get(symbol, ""), exports.get(symbol)) for symbol in sorted({*names, *exports})]


def _read_names(data):
    try:
        with (data / "stocks.csv").open(encoding="utf-8-sig", errors="replace", newline="") as f:
            names = {(row.get("symbol") or "").strip().upper(): (row.get("name") or "").strip()
                     for row in csv.DictReader(f)}
    except FileNotFoundError:
        return {}
    names.pop("", None)
    return names


def _save_names(data, names):
    text = io.StringIO()
    csv.writer(text).writerows([("symbol", "name"), *sorted(names.items())])
    save(data / "stocks.csv", text.getvalue())


def add_stock(data, symbol, name):
    _save_names(data, _read_names(data) | {symbol: name})


def remove_stock(data, symbol):
    """Deletes its export and the number of shares you own too. Its past results stay."""
    for stock in read_stocks(data):
        if stock.symbol == symbol and stock.export:
            stock.export.unlink()
    forum.forget(data / "forum", symbol)
    holdings.forget(data, symbol)
    _save_names(data, {other: name for other, name in _read_names(data).items() if other != symbol})


def saved_days(data, symbol):
    """The days it has a result for, newest first."""
    return sorted((path.stem for path in (data / "results" / symbol).glob("????-??-??.json")), reverse=True)


def read_report(data, symbol, day):
    """None if there isn't one. Ignores what an older or newer version of this program saved differently."""
    try:
        return from_saved(json.loads((data / "results" / symbol / f"{day}.json").read_text(encoding="utf-8")))
    except (OSError, TypeError, ValueError):
        return None


def from_saved(values):
    return Report(**{f.name: values[f.name] for f in fields(Report) if f.name in values})


def latest(data, symbol):
    """Its newest Report, or None."""
    return next((result for day in saved_days(data, symbol) if (result := read_report(data, symbol, day))), None)


def past_symbols(data):
    """Every stock with saved results, including ones you've stopped tracking."""
    return sorted(path.name for path in (data / "results").glob("*") if path.is_dir())


def changes(data, since):
    """[(report, text)] for each new call, red flag or dip from that day on, newest first."""
    found, held = [], holdings.owned(holdings.read(data))
    for stock in read_stocks(data):
        calls = holdings.calls(stock.symbol, held)
        for day, before in pairwise(saved_days(data, stock.symbol)):
            if day < str(since):
                break
            new, old = read_report(data, stock.symbol, day), read_report(data, stock.symbol, before)
            if new and old:
                found += [(new, text) for text in compare(old, new, calls)]
    return sorted(found, key=lambda change: change[0].day, reverse=True)


def compare(old, new, calls):
    """A line for each new call, red flag or dip. `calls` comes from holdings.calls."""
    lines = []
    for label, call in calls:
        before, after = getattr(old, call), getattr(new, call)
        if before != after:
            condition = f"{label[0].lower()}{label[1:]}, " if len(calls) > 1 else ""
            lines.append(f"{condition}\u201c{before}\u201d is now \u201c{after}\u201d")
    known = {text for text, _ in old.flags}
    lines += [f"new red flag, {text}" for text, _ in new.flags if text not in known]
    if new.message and not old.message:
        lines.append(new.message[0])
    return lines


def _is_bank(name):
    """Every bank on NSE has this word in its name and no other company does."""
    return "bank" in name.lower().split()


def is_unrated_bank(result):
    return result.business == "Not rated" and _is_bank(result.name)


def needed(stock, result):
    """(what to add to get it rated, or "", and otherwise why it has no rating or no call, if so)"""
    if result.business == "Not rated" and not stock.export:
        return "Screener export", []
    if is_unrated_bank(result) and result.export:
        return "bank figures", []
    return "", result.notes if result.watch in ("Not rated", "No call") else []


def _read_nse(folder, today):
    """(industries, the index file's date, its ratios, warnings)"""
    try:
        industries = market.industries(folder)
        day, ratios = market.index_ratios(folder)
    except (OSError, AttributeError, LookupError, TypeError, ValueError) as error:
        return {}, None, {}, [f"Couldn't read NSE's index files ({error}), so there's no sector comparison."]
    warnings = []
    if not ratios:
        warnings.append("There are no index figures (NSE's ind_close_all file), so there's no sector comparison.")
    elif today - day > MAX_INDEX_AGE:
        warnings.append("The index figures (NSE's ind_close_all file) are over 30 days old. Save newer ones.")
    if ratios and not industries:
        warnings.append("There's no Nifty 500 list (ind_nifty500list.csv), so only banks get a sector comparison.")
    return industries, day, ratios, warnings


def _rate(stock, name, today, industry, sector, bank, close):
    """(Company or None, scorecard.Result, what charts.yearly gives). `name` is its full one, if that's known."""
    if not stock.export:
        problem = "There's no Screener export for it yet"
    else:
        try:
            company = parse_export(stock.export)
            is_bank = bank is not None or _is_bank(name or company.name)
            return (company, scorecard.rate(company, today, industry, sector, bank, close),
                    charts.yearly(company, is_bank, close))
        except Exception as error:  # whatever is wrong with this file, the other stocks still need their check
            reason = f"{error} is missing" if isinstance(error, KeyError) else error
            problem = f"Couldn't read {stock.export.name} ({reason})"
    return None, scorecard.Result("Not rated", own="Not rated", watch="Not rated",
                                  notes=[f"{problem}, so its fundamentals aren't rated."]), ([], [])


def check_all(data, today):
    """Downloads what's new, checks every stock and saves the results. Returns an Outcome."""
    stocks = read_stocks(data)
    industries, index_day, ratios, warnings = _read_nse(data / "nse", today)
    companies.update(data, today)
    listed = companies.read(data)
    names = {company.symbol: company.name for company in listed}
    # NSE's list has only 500 companies and may not be saved, but financial ones always need to be recognised.
    known = {company.symbol: "Financial Services" for company in listed if company.financial} | industries
    filings, pledges, skipped = redflags.read_saved(data / "nse")
    warnings += skipped
    try:
        banks = read_banks(data / "banks.csv")
    except (OSError, ValueError) as error:
        banks = {}
        warnings.append(f"Couldn't read the bank figures ({error}), so banks aren't rated.")

    funds = {stock.symbol: market.index_funds(known.get(stock.symbol), stock.symbol in banks) for stock in stocks}
    key, failed = prices.read_key(data / "alphavantage_key.txt"), []
    if key:
        codes = {code for group in funds.values() for code in group.values()}
        first_result = min((date.fromisoformat(days[-1]) for symbol in past_symbols(data)
                            if (days := saved_days(data, symbol))), default=today)
        failed += prices.update(data / "prices", list(funds), sorted(codes), key, today, first_result)
    else:
        warnings.append("There's no Alpha Vantage key, so there are no new daily prices. Without them there's no dip "
                        "check, and P/E or P/B is from the day you exported each file.")
    failed += news.update(data / "news", today)
    saved_news = news.read_saved(data / "news", today)

    reports = []
    for stock in stocks:
        symbol, bank, industry = stock.symbol, banks.get(stock.symbol), known.get(stock.symbol)
        weeks = prices.read_stock(data / "prices", symbol, today)
        sector = market.sector_ratio(ratios, industry, is_bank=bank is not None)
        company, result, (years, figures) = _rate(stock, names.get(symbol), today, industry, sector, bank,
                                                  weeks[-1].close if weeks else None)
        name = names.get(symbol) or (company.name if company else stock.name) or symbol
        if industries and not industry and not bank:
            result.notes.append(f"{symbol} isn't in the Nifty 500, so there's no sector comparison. "
                                "Check the symbol if that's a surprise.")
        dip = None
        if weeks:
            dip = dips.find(weeks, [(index, prices.read_fund(data / "prices", code))
                                    for index, code in funds[symbol].items()])
        elif key:
            result.notes.append("There's no price from the last 7 days, so there's no dip check" +
                                (", and P/E or P/B is from the day you exported the file." if company else "."))

        check = redflags.check(symbol, name, filings, pledges, today, is_bank=bank is not None)
        news.check_regulators(check, symbol, name, saved_news, today)
        scorecard.hold_back(result, check, sharp_fall=dip is not None and dip.sharp_fall)
        serious_news = bool(news.find(symbol, name, saved_news, today).serious)
        results_day = company.quarters[-1] if company and company.quarters else None
        report = Report(
            symbol, name, str(today),
            close=weeks[-1].close if weeks else None,
            close_day=str(weeks[-1].day) if weeks else "",
            export=f"{company.name}, results to {results_day:%d %b %Y}" if results_day else "",
            export_price=company.price if company else None,
            business=result.business, price=result.price or "", own=result.own, watch=result.watch,
            held_back=result.held_back,
            message=dips.message(company, result, check, dip, serious_news),
            areas=[[area.name, area.rating or "", area.detail] for area in result.areas],
            price_detail=result.price_detail,
            dip=dip.facts if dip else "",
            flags=[[item.text, item.link] for item in check.flags],
            look=[[item.text, item.link] for item in check.look],
            checked=check.checked, unchecked=check.unchecked,
            serious_news=serious_news, notes=result.notes,
            years=years, charts=figures, closes=[week.adjusted for week in dips.last_year(weeks)] if weeks else [])
        save(data / "results" / symbol / f"{today}.json", json.dumps(vars(report), ensure_ascii=False, indent=1))
        reports.append(report)
    failed += forum.update(data / "forum", {report.symbol: report.name for report in reports}, today)
    return Outcome(reports, index_day, warnings, failed)
