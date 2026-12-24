"""Bank figures typed by hand from each bank's quarterly results release."""
import csv
import io
import re
from dataclasses import dataclass
from datetime import date

from .files import save

COLUMNS = ("symbol", "quarter", "gross_npa", "net_npa", "capital_ratio")


@dataclass
class BankFigures:
    """Ratios are percentages, as the bank reports them."""
    quarter_end: date
    gross_npa: float
    net_npa: float
    capital_ratio: float


def quarter_end(label):
    """Last day of an Indian financial quarter: Q2FY27 ends on 30 September 2026."""
    match = re.fullmatch(r"Q([1-4])\s*FY\s*(?:20)?(\d{2})", (label or "").strip(), re.IGNORECASE)
    if not match:
        raise ValueError(f"quarter should look like Q2FY27, not '{label}'")
    year = 2000 + int(match[2])
    return {
        "1": date(year - 1, 6, 30),
        "2": date(year - 1, 9, 30),
        "3": date(year - 1, 12, 31),
        "4": date(year, 3, 31),
    }[match[1]]


def _percent(row, column):
    text = (row[column] or "").strip().rstrip("%")
    try:
        number = float(text)
    except ValueError:
        number = -1
    if not 0 <= number <= 100:
        raise ValueError(f"{column} should be a percentage, not '{text}'")
    return number


def _figures(row):
    return BankFigures(quarter_end(row["quarter"]), _percent(row, "gross_npa"), _percent(row, "net_npa"),
                       _percent(row, "capital_ratio"))


def read_banks(path):
    """{NSE symbol: newest BankFigures}, or {} if the file doesn't exist."""
    if not path.exists():
        return {}
    banks = {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            try:
                symbol = row["symbol"].strip().upper()
                figures = _figures(row)
            except KeyError as error:
                raise ValueError(f"{path.name} has no {error} column") from None
            except ValueError as error:
                raise ValueError(f"{path.name} line {reader.line_num}: {error}") from None
            if symbol not in banks or figures.quarter_end > banks[symbol].quarter_end:
                banks[symbol] = figures
    return banks


def add_figures(path, row):
    """Adds figures typed like a line of the file, in place of any for the same bank and quarter."""
    quarter = _figures(row).quarter_end
    read_banks(path)  # raises an error that names the line if there's already a mistake in the file
    rows = []
    if path.exists():
        with path.open(encoding="utf-8-sig", newline="") as f:
            rows = [old for old in csv.DictReader(f)
                    if (old["symbol"].strip().upper(), quarter_end(old["quarter"])) != (row["symbol"], quarter)]
    text = io.StringIO()
    writer = csv.DictWriter(text, COLUMNS, extrasaction="ignore")
    writer.writeheader()
    writer.writerows([*rows, row])
    save(path, text.getvalue())
