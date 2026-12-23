"""Rate every Screener export in data/screener, named <NSE symbol>.xlsx."""
import argparse
import sys
import zipfile
from datetime import date
from pathlib import Path

from . import market, redflags, scorecard
from .banks import read_banks
from .screener import parse_export

DEFAULT_DATA = Path(__file__).resolve().parent.parent / "data"


def _format_items(items):
    lines = []
    for item in items:
        lines.append(f"    {item.text}")
        if item.link:
            lines.append(f"      {item.link}")
    return lines


def format_check(check):
    if check.flags:
        lines = ["  RED FLAGS", *_format_items(check.flags)]
    elif not check.unchecked:
        lines = ["  Red flags: none found"]
    elif check.checked:
        lines = ["  Red flags: none found so far, but the checks aren't complete"]
    else:
        lines = ["  Red flags: not checked"]
    if check.look:
        lines += ["  Worth a look", *_format_items(check.look)]
    if check.checked:
        lines += ["  Checked", *(f"    {text}" for text in check.checked)]
    if check.unchecked:
        lines += ["  NOT CHECKED", *(f"    {text}" for text in check.unchecked)]
    return lines


def format_result(symbol, company, result, check):
    lines = [f"{symbol}: {company.name}"]
    if result.business != "Not rated":
        lines.append(f"  Business: {result.business.upper()}   Price: {(result.price or 'unknown').upper()}")
        lines.append(f"  If you own it: {result.own}   If you're watching: {result.watch}")
    if result.held_back:
        lines.append(f"  {result.held_back}")
    lines += [f"    {a.name:<11}{a.rating or '-':<8}{a.detail}" for a in result.areas]
    if result.price_detail:
        lines.append(f"    {'Price':<19}{result.price_detail}")
    lines += format_check(check)
    lines += [f"  Note: {note}" for note in result.notes]
    return "\n".join(lines)


def read_nse(folder, today):
    """Industries and index ratios from the saved NSE files, with a line saying what was found."""
    try:
        industries = market.industries(folder)
        index_date, ratios = market.index_ratios(folder)
    except (OSError, LookupError, ValueError) as error:
        return {}, {}, f"Warning: couldn't read the NSE files in {folder} ({error}); no sector comparison."
    if not ratios:
        return industries, {}, f"No ind_close_all file in {folder}, so no sector comparison (see README)."
    message = f"Sector figures: NSE file of {index_date:%d %b %Y}. Stock prices: the day you exported each file."
    if (today - index_date).days > 30:
        message += "\nWarning: the NSE file is over 30 days old; save a newer one."
    if not industries:
        message += f"\nNo ind_nifty500list.csv in {folder}, so only banks get a sector comparison."
    return industries, ratios, message


def main():
    parser = argparse.ArgumentParser(prog="analyser", description=__doc__)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA, help="data folder")
    args = parser.parse_args()

    files = sorted(f for f in (args.data / "screener").glob("*.xlsx") if not f.name.startswith("~$"))
    if not files:
        print(f"No Screener exports in {args.data / 'screener'}. Save them as <NSE symbol>.xlsx.")
        return 1

    try:
        banks = read_banks(args.data / "banks.csv")
    except (OSError, ValueError) as error:
        print(f"Couldn't read the bank figures: {error}")
        return 1
    today = date.today()
    industries, ratios, message = read_nse(args.data / "nse", today)
    filings, pledges, problems = redflags.read_saved(args.data / "nse")
    print("\n".join([message, *problems]) + "\n")

    for path in files:
        symbol = path.stem.upper()
        bank, industry = banks.get(symbol), industries.get(symbol)
        sector = market.sector_ratio(ratios, industry, is_bank=bank is not None)
        try:
            company = parse_export(path)
            result = scorecard.rate(company, today, industry, sector, bank)
        except KeyError as error:
            print(f"{symbol}: couldn't read {path.name} ({error} is missing)\n")
            continue
        except (OSError, ValueError, zipfile.BadZipFile) as error:
            print(f"{symbol}: couldn't read {path.name} ({error})\n")
            continue
        if industries and not industry and not bank:
            result.notes.append(f"{symbol} isn't in the Nifty 500, so no sector comparison. Check the file name.")
        check = redflags.check(symbol, company.name, filings, pledges, today, is_bank=bank is not None)
        scorecard.hold_back(result, check)
        print(format_result(symbol, company, result, check) + "\n")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")  # so a ₹ in a filing can't crash redirected output
    sys.exit(main())
