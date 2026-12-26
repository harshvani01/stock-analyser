"""Check every stock you track and print the results. To see them on a web page, run analyser.web instead."""
import argparse
import sys
from datetime import date
from pathlib import Path

from . import forum, holdings, news, report

DEFAULT_DATA = Path(__file__).resolve().parent.parent / "data"


def _format_items(items):
    lines = []
    for text, link in items:
        lines.append(f"    {text}")
        if link:
            lines.append(f"      {link}")
    return lines


def format_checks(result):
    if result.flags:
        lines = ["  RED FLAGS", *_format_items(result.flags)]
    elif result.unchecked:
        lines = ["  Red flags: none found so far, but the checks aren't complete"]
    else:
        lines = ["  Red flags: none found"]
    if result.look:
        lines += ["  Worth a look", *_format_items(result.look)]
    lines += ["  Checked", *(f"    {text}" for text in result.checked)]
    if result.unchecked:
        lines += ["  NOT CHECKED (the README says which files to save)", *(f"    {text}" for text in result.unchecked)]
    return lines


def format_news(found):
    lines = []
    if found.serious:
        lines += ["  NEWS THAT MAY BE SERIOUS", *_format_items((item.text, item.link) for item in found.serious)]
    if found.other:
        lines += ["  Other news" if found.serious else "  News",
                  *_format_items((item.text, item.link) for item in found.other)]
    if found.more:
        lines.append(f"    and {found.more} more")
    if not lines:
        lines = ["  News: no headline names it"]
    return [*lines, f"    ({found.covered})"]


def format_opinions(thread):
    """`thread` is a forum.Thread, or None if the forum hasn't been checked for this stock yet."""
    if not thread or not thread.title:
        return ["  What investors say: " + ("no thread about it was found on ValuePickr" if thread else
                                            "its thread on ValuePickr hasn't been read yet")]
    lines = [f"  What investors say on ValuePickr: {thread.title}", f"    {thread.link}", f"    {thread.activity}"]
    if thread.posts:
        lines += [*_format_items((f"{day}, {author}: {text}", link) for day, author, _, text, link in thread.posts),
                  "    (Opinions, not facts, and they never change the call. Shared under CC BY-NC-SA 3.0)"]
    return lines


def format_report(result, found, thread, held):
    """`result` is a report.Report, `found` what news.find returned for it, and `thread` what forum.find did.

    `held` comes from holdings.owned.
    """
    lines = [f"{result.symbol}: {result.name}", *(f"  {line}" for line in result.message)]
    if result.symbol in held:
        lines.append(f"  {holdings.describe(held[result.symbol], result)}")
    if result.business != "Not rated":
        lines.append(f"  Business: {result.business.upper()}   Price: {(result.price or 'unknown').upper()}")
        lines.append("  " + "   ".join(f"{label}: {getattr(result, call)}"
                                       for label, call in holdings.calls(result.symbol, held)))
    if result.held_back:
        lines.append(f"  {result.held_back}")
    if result.serious_news:
        lines.append("  Some recent headlines sound serious. Read them below before you act.")
    lines += [f"    {name:<15}{rating or '-':<8}{detail}" for name, rating, detail in result.areas]
    if result.price_detail:
        lines.append(f"    {'Price':<23}{result.price_detail}")
    if result.dip:
        lines.append(f"    {'Dip':<23}{result.dip}")
    lines += [*format_checks(result), *format_news(found), *format_opinions(thread),
              "  Look further", *_format_items((item.text, item.link) for item in found.further)]
    lines += [f"  Note: {note}" for note in result.notes]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(prog="analyser", description=__doc__)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA, help="data folder")
    args = parser.parse_args()
    if not report.read_stocks(args.data):
        print("There are no stocks to check yet. Add one on the web page (analyser.web), or save its Screener export "
              f"as {args.data / 'screener' / '<NSE symbol>.xlsx'}.")
        return 1

    today = date.today()
    outcome = report.check_all(args.data, today)
    if outcome.index_day:
        print(f"Sector figures: NSE file of {outcome.index_day:%d %b %Y}.")
    print("\n".join([*outcome.warnings, *outcome.failed]) + "\n")
    held = holdings.owned(holdings.read(args.data))
    if held:
        latest = {result.symbol: result for result in outcome.reports}
        print(f"Stocks you own\n  {holdings.summary(held, latest)}\n")
    saved_news = news.read_saved(args.data / "news", today)
    for result in outcome.reports:
        print(format_report(result, news.find(result.symbol, result.name, saved_news, today),
                            forum.find(args.data / "forum", result.symbol), held) + "\n")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")  # so a ₹ in a filing can't crash redirected output
    sys.exit(main())
