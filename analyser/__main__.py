"""Rate every Screener export in data/screener, named <NSE symbol>.xlsx."""
import argparse
import sys
import zipfile
from datetime import date
from pathlib import Path

from . import dips, market, news, prices, redflags, scorecard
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


def format_news(found):
    lines = []
    if found.serious:
        lines += ["  NEWS THAT MAY BE SERIOUS", *_format_items(found.serious)]
    if found.other:
        lines += ["  Other news" if found.serious else "  News", *_format_items(found.other)]
    if found.more:
        lines.append(f"    and {found.more} more")
    if not lines:
        lines = ["  News: no headline names it"]
    return [*lines, f"    ({found.covered})", "  Search Reddit", f"    {found.reddit}"]


def format_result(symbol, company, result, check, dip, found):
    lines = [f"{symbol}: {company.name}"]
    lines += [f"  {line}" for line in dips.message(company, result, check, dip, bool(found.serious))]
    if result.business != "Not rated":
        lines.append(f"  Business: {result.business.upper()}   Price: {(result.price or 'unknown').upper()}")
        lines.append(f"  If you own it: {result.own}   If you're watching: {result.watch}")
    if result.held_back:
        lines.append(f"  {result.held_back}")
    if found.serious:
        lines.append("  Some recent headlines sound serious. Read them below before you act.")
    lines += [f"    {a.name:<11}{a.rating or '-':<8}{a.detail}" for a in result.areas]
    if result.price_detail:
        lines.append(f"    {'Price':<19}{result.price_detail}")
    if dip:
        lines.append(f"    {'Dip':<19}{dip.facts}")
    lines += format_check(check)
    lines += format_news(found)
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
    message = f"Sector figures: NSE file of {index_date:%d %b %Y}."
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

    symbols = [path.stem.upper() for path in files]
    funds = {symbol: market.index_funds(industries.get(symbol), symbol in banks) for symbol in symbols}
    folder, key = args.data / "prices", prices.read_key(args.data / "alphavantage_key.txt")
    if key:
        codes = {code for group in funds.values() for code in group.values()}
        problems += prices.update(folder, symbols, sorted(codes), key, today)
    else:
        problems.append("No Alpha Vantage key, so no new daily prices (see README). Without them there's no dip check, "
                        "and P/E or P/B is from the day you exported each file.")
    problems += news.update(args.data / "news", today)
    saved_news = news.read_saved(args.data / "news", today)
    print("\n".join([message, *problems]) + "\n")

    for path, symbol in zip(files, symbols):
        bank, industry = banks.get(symbol), industries.get(symbol)
        sector = market.sector_ratio(ratios, industry, is_bank=bank is not None)
        weeks = prices.read_stock(folder, symbol, today)
        try:
            company = parse_export(path)
            result = scorecard.rate(company, today, industry, sector, bank, weeks[-1].close if weeks else None)
        except KeyError as error:
            print(f"{symbol}: couldn't read {path.name} ({error} is missing)\n")
            continue
        except (OSError, ValueError, zipfile.BadZipFile) as error:
            print(f"{symbol}: couldn't read {path.name} ({error})\n")
            continue
        if industries and not industry and not bank:
            result.notes.append(f"{symbol} isn't in the Nifty 500, so no sector comparison. Check the file name.")
        dip = None
        if weeks:
            dip = dips.find(weeks, [(name, prices.read_fund(folder, code)) for name, code in funds[symbol].items()])
        elif key:
            result.notes.append("No price from the last 7 days, so there's no dip check, "
                                "and P/E or P/B is from the day you exported the file.")
        check = redflags.check(symbol, company.name, filings, pledges, today, is_bank=bank is not None)
        news.check_regulators(check, symbol, company.name, saved_news, today)
        scorecard.hold_back(result, check, sharp_fall=dip is not None and dip.sharp_fall)
        found = news.find(symbol, company.name, saved_news, today)
        print(format_result(symbol, company, result, check, dip, found) + "\n")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")  # so a ₹ in a filing can't crash redirected output
    sys.exit(main())
