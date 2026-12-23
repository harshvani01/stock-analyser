"""Read the 'Data Sheet' tab of a Screener.in "Export to Excel" workbook.

Amounts are in Rs crore. Lists are aligned with `years` or `quarters`, oldest first.
"""
from dataclasses import dataclass
from datetime import date, timedelta

from .xlsx import read_sheet

_EXCEL_EPOCH = date(1899, 12, 30)


@dataclass
class Company:
    name: str
    market_cap: float
    years: list
    annual: dict
    prices: list
    shares: list
    quarters: list
    quarterly: dict
    price: float | None = None  # on the day of the export, like market_cap


def parse_export(path):
    cells = read_sheet(path, "Data Sheet")
    labels = {row: str(value).strip() for (row, col), value in cells.items() if col == 1}

    def find(label, start=1):
        row = next((r for r in sorted(labels) if r >= start and labels[r].lower() == label.lower()), None)
        if row is None:
            raise ValueError(f"'{label}' not found; is this a Screener export?")
        return row

    def date_columns(header):
        # Companies with a short history have blank leading columns.
        return sorted(col for (row, col), value in cells.items() if row == header and col > 1 and isinstance(value, float))

    def values(row, columns):
        return [cells.get((row, col)) for col in columns]

    def block(marker, columns):
        row = find("Report Date", find(marker)) + 1
        rows = {}
        while row in labels:
            rows[labels[row]] = values(row, columns)
            row += 1
        return rows

    def dates(marker):
        header = find("Report Date", find(marker))
        columns = date_columns(header)
        return columns, [_EXCEL_EPOCH + timedelta(days=int(cells[(header, c)])) for c in columns]

    price_row = next((row for row, label in labels.items() if label.lower() == "current price"), None)
    year_columns, years = dates("PROFIT & LOSS")
    quarter_columns, quarters = dates("Quarters")
    annual = {}
    for marker in ("PROFIT & LOSS", "BALANCE SHEET", "CASH FLOW:"):
        annual.update(block(marker, year_columns))

    return Company(
        name=str(cells.get((1, 2), "Unknown")).strip(),
        market_cap=cells[(find("Market Capitalization"), 2)],
        years=years,
        annual=annual,
        prices=values(find("PRICE:"), year_columns),
        shares=values(find("Adjusted Equity Shares in Cr"), year_columns),
        quarters=quarters,
        quarterly=block("Quarters", quarter_columns),
        price=cells.get((price_row, 2)),
    )
