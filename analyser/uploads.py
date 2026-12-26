"""Files uploaded on the web page. Each one is read before it's saved, so you hear about a wrong file at once."""
import csv
import hashlib
import io
import re
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

from . import companies, market, redflags, report
from .files import save
from .screener import parse_export


class Mistake(ValueError):
    """Something typed or uploaded that can't be used. The page shows its message."""


def is_workbook(content):
    return content.startswith(b"PK")


def save_all(data, files, stock=None):
    """Saves each (name, content) where the check looks for it, or none of them if one can't be used.

    A Screener export is for `stock`, a report.Stock. Without one, it's for the company it names, which gets added.
    """
    if not files:
        raise Mistake("Choose a file first.")
    steps, problems, exports = [], [], {}
    for name, content in files:
        try:
            if not is_workbook(content):
                steps.append(partial(save, data / "nse" / _nse_name(name, content), content))
                continue
            company = _read_export(name, content).name
            found = stock or _stock_called(company, data, name)
            if found.symbol in exports:
                raise Mistake(f"{exports[found.symbol]} and {name} are both for {company}. Upload only the newer one.")
            exports[found.symbol] = name
            if not stock:
                steps.append(partial(report.add_stock, data, found.symbol, found.name))
            steps.append(partial(save, found.export or data / "screener" / f"{found.symbol}.xlsx", content))
        except Mistake as mistake:
            problems.append(str(mistake))
    if problems:
        raise Mistake(" ".join(problems) + (" Nothing was saved." if len(files) > 1 else ""))
    for step in steps:
        step()


def _read_export(name, content):
    try:
        return parse_export(io.BytesIO(content))
    except Exception:  # there are many ways to not be a Screener export
        raise Mistake(f"{name} isn't a Screener export. Click Export to Excel on the company's Screener page, "
                      "and upload that file unchanged.") from None


def _stock_called(company, data, name):
    """The report.Stock with this company's name. You may track some that aren't in the list of companies."""
    tracked = {stock.symbol: stock for stock in report.read_stocks(data)}
    listed = companies.read(data)
    known = {item.symbol for item in listed}
    listed += [companies.Company(stock.symbol, stock.name) for stock in tracked.values() if stock.symbol not in known]
    found = companies.named(company, listed)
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
        raise Mistake(f"{name} isn't one of the NSE files this can use. "
                      "Upload it unchanged, with the name NSE gave it.")
    return new_name
