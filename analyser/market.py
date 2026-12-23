"""Industry and sector data from two NSE files you save by hand in data/nse.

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


def _rows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def industries(folder):
    """{NSE symbol: industry} for Nifty 500 companies, or {} if the list isn't saved."""
    path = folder / "ind_nifty500list.csv"
    if not path.exists():
        return {}
    return {row["Symbol"].strip(): row["Industry"].strip() for row in _rows(path)}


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


def sector_ratio(ratios, industry, is_bank):
    """(index name, its P/E, or P/B for a bank), or None if there's nothing to compare with."""
    if is_bank:
        index, ratio = BANK_INDEX, "P/B"
    elif industry:
        index, ratio = SECTOR_INDEX.get(industry, DEFAULT_INDEX), "P/E"
    else:
        return None
    value = ratios.get(index.lower(), {}).get(ratio)
    return (index, value) if value else None
