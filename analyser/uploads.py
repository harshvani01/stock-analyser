"""Files uploaded on the web page. Each one is read before it's saved, so you hear about a wrong file at once."""
import csv
import hashlib
import io
import re
from datetime import date
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

from . import companies, holdings, market, redflags, report
from .files import save
from .screener import parse_export


class Mistake(ValueError):
    """Something typed or uploaded that can't be used. The page shows its message."""


def is_workbook(content):
    return content.startswith(b"PK")


def save_all(data, files, stock=None):
    """Saves each (name, content) where the check looks for it, or none of them if one can't be used.

    A Screener export is for `stock`, a report.Stock. Without one, it's for the company it names, which gets added.
    A broker's holdings file adds every company whose shares are in it.
    """
    if not files:
        raise Mistake("Choose a file first.")
    steps, problems, used = [], [], {}  # used: symbol or broker -> the name of the file for it
    for name, content in files:
        try:
            if not is_workbook(content):
                steps.append(partial(save, data / "nse" / _nse_name(name, content), content))
            elif export := _read(parse_export, content):
                found = stock or _stock_called(export.name, data, name)
                _use_once(used, found.symbol, name, f"for {export.name}")
                if not stock:
                    steps.append(partial(report.add_stock, data, found.symbol, found.name))
                steps.append(partial(save, found.export or data / "screener" / f"{found.symbol}.xlsx", content))
            elif owned := _read(holdings.read_file, content):
                broker, rows = owned
                _use_once(used, broker, name, f"from {broker}")
                steps += _own(data, broker, rows, name)
            else:
                raise _unusable(name)
        except Mistake as mistake:
            problems.append(str(mistake))
    if problems:
        raise Mistake(" ".join(problems) + (" Nothing was saved." if len(files) > 1 else ""))
    for step in steps:
        step()


def _use_once(used, key, name, about):
    if key in used:
        raise Mistake(f"{used[key]} and {name} are both {about}. Upload only the newer one.")
    used[key] = name


def _read(parse, content):
    """None if it isn't the kind of workbook that `parse` is for."""
    try:
        return parse(io.BytesIO(content))
    except Exception:  # there are many ways to be another kind
        return None


def _unusable(name):
    return Mistake(f"{name} isn't a file this can use. Upload a Screener export, a holdings file from Groww or "
                   "Zerodha's Console, or one of NSE's files, exactly as you downloaded it.")


def _own(data, broker, rows, name):
    """The steps that save the shares in a broker's file and add the stocks. Funds and bonds are left out."""
    listed, held, left_out, steps = _listed(data, report.read_stocks(data)), {}, [], []
    for title, isin, holding in rows:
        company = None
        if companies.ORDINARY_SHARE.fullmatch(isin):
            company = companies.with_isin(isin, listed) or companies.named(title, listed)
        if not company:
            left_out.append(title)
            continue
        held[company.symbol] = holdings.add(held.get(company.symbol), holding)
        steps.append(partial(report.add_stock, data, company.symbol, company.name))
    if not held:
        raise Mistake(f"There are no shares of NSE companies in {name}. If you've sold them all, "
                      "empty the boxes for your shares on each stock's page.")
    return [*steps, partial(holdings.save_broker, data, broker, held, left_out, date.today())]


def _listed(data, tracked):
    """Every companies.Company, with those you track that aren't in the list."""
    listed = companies.read(data)
    known = {company.symbol for company in listed}
    return listed + [companies.Company(stock.symbol, stock.name) for stock in tracked if stock.symbol not in known]


def _stock_called(company, data, name):
    """The report.Stock with this company's name."""
    tracked = {stock.symbol: stock for stock in report.read_stocks(data)}
    found = companies.named(company, _listed(data, tracked.values()))
    if not found:
        raise Mistake(f"It isn't clear which NSE stock {name} is for. The company in it is {company}. "
                      "Add that stock by its name first, then upload the file on its own page.")
    return report.Stock(found.symbol, found.name, tracked[found.symbol].export if found.symbol in tracked else None)


def _nse_name(name, content):
    """The name to save an NSE file under. Two companies' filings can come with the same name, so those get new ones."""
    index_file = re.match(r"ind_close_all_\d{8}|ind_nifty500list", name)
    with TemporaryDirectory() as folder:
        path = Path(folder) / (f"{index_file[0]}.csv" if index_file else "other.csv")
        path.write_bytes(content)
        try:
            if index_file:
                usable = market.index_ratios(path.parent)[1] or market.industries(path.parent)
                new_name = path.name
            else:
                filings, pledges = redflags.read_file(path)
                usable = filings or pledges
                new_name = f"{'filings' if filings else 'pledges'}-{hashlib.sha256(content).hexdigest()[:12]}.csv"
        except (AttributeError, LookupError, TypeError, ValueError, csv.Error):
            usable = None
    if not usable:
        raise _unusable(name)
    return new_name
