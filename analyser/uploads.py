"""Files uploaded on the web page. Each one is read before it's saved, so you hear about a wrong file at once."""
import csv
import hashlib
import io
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from . import market, redflags
from .files import save
from .screener import parse_export


class Mistake(ValueError):
    """Something typed or uploaded that can't be used. The page shows its message."""


def is_workbook(content):
    return content.startswith(b"PK")


def save_all(data, files, stock=None):
    """Saves each (name, content) where the check looks for it, or none of them if one can't be used.

    `stock` is the report.Stock that a Screener export is for.
    """
    if not files:
        raise Mistake("Choose a file first.")
    places = [_place(data, name, content, stock) for name, content in files]
    for path, (_, content) in zip(places, files):
        save(path, content)


def _place(data, name, content, stock):
    if not is_workbook(content):
        return data / "nse" / _nse_name(name, content)
    if not stock:
        raise Mistake(f"{name} is an Excel file. Upload a Screener export on its stock's page.")
    try:
        parse_export(io.BytesIO(content))
    except Exception:  # there are many ways to not be a Screener export
        raise Mistake(f"{name} isn't a Screener export. Click Export to Excel on the company's Screener page, "
                      "and upload that file unchanged.") from None
    return stock.export or data / "screener" / f"{stock.symbol}.xlsx"


def _nse_name(name, content):
    """The name to save an NSE file under. Two companies' filings can come with the same name, so those get new ones."""
    index_file = re.match(r"ind_close_all_\d{8}|ind_nifty500list", name)
    with TemporaryDirectory() as folder:
        path = Path(folder) / (f"{index_file[0]}.csv" if index_file else "other.csv")
        path.write_bytes(content)
        try:
            if index_file:
                usable = market.index_ratios(path.parent)[1] or market.company_names(path.parent)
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
