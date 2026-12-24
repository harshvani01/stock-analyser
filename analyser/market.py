"""Industry and sector data from two NSE files you save by hand in data/nse, and the fund that tracks each index.

NSE's terms ban automated downloads, so nothing here uses the network.
"""
import csv
import re
from datetime import datetime

# Nifty 500 industry name -> the NSE index used as its sector comparison.
SECTOR_INDEX = {
    "Automobile and Auto Components": "Nifty Auto",
    "Capital Goods": "Nifty Capital Goods",
    "Chemicals": "Nifty Chemicals",
    "Construction": "Nifty Construction",
    "Construction Materials": "Nifty Cement",
    "Consumer Durables": "Nifty Consumer Durables",
    "Consumer Services": "Nifty Consumer Services",
    "Fast Moving Consumer Goods": "Nifty FMCG",
    "Financial Services": "Nifty Financial Services",
    "Healthcare": "Nifty Healthcare Index",
    "Information Technology": "Nifty IT",
    "Media Entertainment & Publication": "Nifty Media",
    "Metals & Mining": "Nifty Metal",
    "Oil Gas & Consumable Fuels": "Nifty Oil & Gas",
    "Power": "Nifty Power",
    "Realty": "Nifty Realty",
    "Services": "Nifty Services Sector",
    "Telecommunication": "Nifty Telecommunications",
}
DEFAULT_INDEX = "Nifty 500"
BANK_INDEX = "Nifty Bank"

# Index -> a fund that tracks it (its code on mfapi.in), to show how the index moved. The other sectors have no
# suitable fund, so their stocks are compared with the whole market only.
INDEX_FUND = {
    "Nifty 500": 147625,
    "Nifty Auto": 150643,
    "Nifty Bank": 147620,
    "Nifty Cement": 154476,
    "Nifty Chemicals": 153934,
    "Nifty Financial Services": 152577,
    "Nifty FMCG": 149072,
    "Nifty Healthcare Index": 148957,
    "Nifty IT": 150468,
    "Nifty Metal": 152769,
    "Nifty Oil & Gas": 152748,
    "Nifty Power": 153744,  # tracks the BSE Power index instead
    "Nifty Realty": 152521,
}


def _rows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def industries(folder):
    """{NSE symbol: industry} for Nifty 500 companies, or {} if the list isn't saved."""
    path = folder / "ind_nifty500list.csv"
    if not path.exists():
        return {}
    return {row["Symbol"].strip(): row["Industry"].strip() for row in _rows(path)}


def company_names(folder):
    """{NSE symbol: company name} for Nifty 500 companies, or {} if the list isn't saved."""
    path = folder / "ind_nifty500list.csv"
    if not path.exists():
        return {}
    return {row["Symbol"].strip(): row["Company Name"].strip() for row in _rows(path) if row.get("Company Name")}


def index_ratios(folder):
    """(date, {lower-case index name: {"P/E": x, "P/B": y}}) from the newest ind_close_all_DDMMYYYY.csv.

    (None, {}) if there isn't one.
    """
    dated = []
    for path in folder.glob("ind_close_all_*.csv"):
        match = re.match(r"ind_close_all_(\d{8})", path.name)
        if match:
            dated.append((datetime.strptime(match[1], "%d%m%Y").date(), path))
    if not dated:
        return None, {}
    day, path = max(dated)
    return day, {
        row["Index Name"].strip().lower(): {
            ratio: float(row[ratio]) for ratio in ("P/E", "P/B") if row[ratio] not in ("", "-")
        }
        for row in _rows(path)
    }


def _sector_index(industry, is_bank):
    if is_bank:
        return BANK_INDEX
    return SECTOR_INDEX.get(industry, DEFAULT_INDEX) if industry else None


def sector_ratio(ratios, industry, is_bank):
    """(index name, its P/E, or P/B for a bank), or None if there's nothing to compare with."""
    index = _sector_index(industry, is_bank)
    value = ratios.get(index.lower(), {}).get("P/B" if is_bank else "P/E") if index else None
    return (index, value) if value else None


def index_funds(industry, is_bank):
    """{index name: fund code} to compare a stock's moves with: its sector, if a fund tracks it, then the market."""
    names = (_sector_index(industry, is_bank), DEFAULT_INDEX)
    return {name: INDEX_FUND[name] for name in names if name in INDEX_FUND}
