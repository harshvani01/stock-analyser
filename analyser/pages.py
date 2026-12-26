"""The web page's HTML. It uses no JavaScript.

`tag` escapes everything except Html, so text from headlines, files and forms can't add markup of its own.
"""
import re
from collections import defaultdict
from datetime import date, datetime
from html import escape
from urllib.parse import quote, urlencode

from . import companies, forum, holdings, mail, report
from .daily import CHECK_HOUR
from .scorecard import DEBT_STRONG, GROWTH_STRONG, ROCE_STRONG, percent_change

EMPTY = {"input", "link", "meta"}  # elements that have no closing tag
GOOD = {"Strong", "Cheap", "Buy", "Hold, OK to add"}
BAD = {"Weak", "Expensive", "Avoid", "Consider selling"}
MAX_CHOICES = 10  # companies to list when what you typed fits more than one
BUSY = "Checking your stocks now. Reload this page in a moment to see the new results. "

ALPHA_VANTAGE = "https://www.alphavantage.co/support/#api-key"
SCREENER = "https://www.screener.in"
ALL_REPORTS = "https://www.nse.in/all-reports"
NIFTY_500 = "https://www.nse.in/static/products-services/indices-nifty500-index"
PLEDGED_DATA = "https://www.nse.in/companies-listing/corporate-filings-pledged-data"
ANNOUNCEMENTS = "https://www.nse.in/companies-listing/corporate-filings-announcements"
APP_PASSWORDS = "https://myaccount.google.com/apppasswords"

# What to search for on Screener: the scorecard's tests for a strong business, apart from the one for cash.
WORTH = 5000  # crores of rupees; smaller companies are left out
STRONG_ONES = (f"Market Capitalization > {WORTH}",
               f"Sales growth 5Years > {100 * GROWTH_STRONG:.0f}",
               f"Profit growth 5Years > {100 * GROWTH_STRONG:.0f}",
               f"Average return on capital employed 5Years > {100 * ROCE_STRONG:.0f}",
               f"Debt to equity < {DEBT_STRONG}")
DROPPED = 20  # % below the highest price in a year

ENOUGH_WEEKS = 52  # the track record warns that it says little until a line covers this many
IF_OWNED = {"Buy": "\u201cHold, OK to add\u201d", "Wait": "\u201cHold, don't add\u201d or \u201cHold, watch\u201d",
            "Avoid": "\u201cConsider selling\u201d"}

# Plain names for FinanceDatabase's sectors.
SECTORS = {
    "Communication Services": "Telecom and internet",
    "Consumer Discretionary": "Cars, shops and hotels",
    "Consumer Staples": "Food and household goods",
    "Energy": "Oil, gas and coal",
    "Financials": "Other financial companies (these can't be rated yet)",
    "Health Care": "Health care",
    "Industrials": "Engineering and transport",
    "Information Technology": "IT",
    "Materials": "Metals, cement and chemicals",
    "Real Estate": "Real estate",
    "Utilities": "Power and gas",
}


class Html(str):
    """Markup that's ready to use."""


def _join(parts):
    return "".join(part if isinstance(part, Html) else _join(part) if isinstance(part, (list, tuple)) else
                   escape(str(part)) for part in parts if part is not None)


def tag(name, /, *parts, **attributes):
    """tag("p", "Hi", class_="big") is <p class="big">Hi</p>. Anything that's None is left out."""
    written = "".join(f' {key.strip("_").replace("_", "-")}="{escape(str(value))}"'
                      for key, value in attributes.items() if value is not None)
    return Html(f"<{name}{written}>" + ("" if name in EMPTY else f"{_join(parts)}</{name}>"))


def stock_url(symbol, day=None):
    return f"/stock/{quote(symbol, safe='')}" + (f"?day={day}" if day else "")


def _outside(text, url):
    """A link to another site, or just the text if there's no web address."""
    if not url.startswith(("https://", "http://")):
        return text
    return tag("a", text, href=url, target="_blank", rel="noreferrer")


def _day(text):
    return f"{date.fromisoformat(text):%d %b %Y}"


def _badge(text, tone=None):
    tone = tone or ("good" if text in GOOD else "bad" if text in BAD else "plain")
    return tag("span", text, class_=f"badge {tone}")


def _list(items):
    return tag("ul", [tag("li", item) for item in items])


def _linked(items):
    return _list([_outside(text, url) for text, url in items])


def _field(label, hint=None, **attributes):
    return tag("label", label, tag("input", **attributes), hint and tag("small", hint))


def _files_field():
    return _field("Files", type="file", name="files", multiple="", accept=".xlsx,.csv")


def _form(action, *fields, button=None):
    return tag("form", *fields, button and tag("button", button), action=action, method="post",
               enctype="multipart/form-data")


def _page(title, *parts, refresh=None):
    head = tag("head",
               tag("meta", charset="utf-8"),
               tag("meta", name="viewport", content="width=device-width, initial-scale=1"),
               refresh and tag("meta", http_equiv="refresh", content=refresh),
               tag("title", f"{title} | Stock analyser"),
               tag("link", rel="stylesheet", href="/style.css"))
    body = tag("body",
               tag("header", tag("a", "Stock analyser", href="/"),
                   tag("nav", tag("a", "Find stocks", href="/find"), tag("a", "Track record", href="/record"),
                       tag("a", "Settings", href="/settings"))),
               tag("main", tag("h1", title), [part for part in parts if part]),
               tag("footer", "For your own research, not investment advice. Announcements are from RBI and SEBI, "
                             "headlines from BusinessLine, prices from Alpha Vantage and mfapi.in, what investors say "
                             "from ValuePickr, and company names and sectors from FinanceDatabase."))
    return "<!doctype html>\n" + tag("html", head, body, lang="en")


def message(title, text):
    return _page(title, tag("p", text), tag("p", tag("a", "Back to your stocks", href="/")))


def checking():
    """Loads itself again every 3 seconds, until the check is done."""
    return _page(
        "Checking your stocks",
        tag("p", "Getting the latest announcements, headlines, prices and forum posts. The first time this can take a "
                 "few minutes, and after that usually less than one. This page then shows the results by itself."),
        refresh=3)


def _problem(text):
    return text and tag("p", text, class_="problem", role="alert")


def _table(titles, lines):
    return tag("div", tag("table", tag("thead", tag("tr", [tag("th", title) for title in titles])),
                          tag("tbody", lines)), class_="wide")


def _results(first_title, rows, calls, more=("Latest price",)):
    """A table with a line for each (first cell, report.Report or None, the cells under the `more` titles).

    `calls` are (title, the Report field with the call).
    """
    lines = []
    for first, result, cells in rows:
        if result and result.business != "Not rated":
            ratings = [tag("td", _badge(text)) for text in (
                *(getattr(result, call) for _, call in calls), result.business, result.price or "Unknown")]
        else:
            ratings = tag("td", _badge("Not rated") if result else "Not checked yet", colspan=len(calls) + 2)
        flags = None
        if result:
            flags = (_badge(len(result.flags), "bad") if result.flags else
                     "None so far" if result.unchecked else "None")
        lines.append(tag("tr", tag("td", first), ratings, [tag("td", cell) for cell in cells], tag("td", flags)))
    return _table((first_title, *(title for title, _ in calls), "Business", "Price", *more, "Red flags"), lines)


def _latest_price(result):
    price, where = holdings.latest_price(result)
    return f"{holdings.rupees(price, 2)} {where}" if price else "Not known"


def home(rows, changes, stopped, listed, sources, last, busy, problem, typed):
    """`rows` are (report.Stock, its latest Report or None). `stopped` are the symbols you no longer track.

    `listed` has every companies.Company, `sources` comes from holdings.read, and `last` from daily.DailyCheck.
    """
    held = holdings.owned(sources)
    owned = [row for row in rows if row[0].symbol in held]
    watched = [(_about(*row), row[1], [_latest_price(row[1])]) for row in rows if row[0].symbol not in held]
    return _page(
        "Your stocks",
        _problem(problem),
        rows and _status(last, busy),
        None if rows else tag("p", "You aren't tracking any stocks yet. Add the first one below, or upload your "
                                   "broker's holdings file to add all the ones you own. Not sure where to start? ",
                              tag("a", "Find some strong companies", href="/find"), "."),
        owned and _owned(owned, held, sources),
        watched and [
            tag("h2", "Stocks you're watching") if owned else None,
            _results("Stock", watched, [("What to do", "watch")] if owned else holdings.calls("", {})),
            None if owned else tag("p", "Own any of these? Type your shares on the stock's page, or upload your "
                                        "broker's holdings file below. Then you see only the call that matters to "
                                        "you, and what your shares are worth.", class_="muted")],
        rows and [tag("h2", "Changes in the last 7 days"), _changes(changes)],
        _add_form("Add a stock", listed, typed.get("company")),
        tag("section", tag("h2", "Add or update several at once"),
            _list([
                [tag("b", "Fundamentals: "), "open each company on ", _outside("Screener", SCREENER), ", sign in (a "
                 "free account is enough) and click ", tag("b", "Export to Excel"), ". You can upload many of these "
                 "files together. New companies are added, and the ones you have get their latest figures."],
                [tag("b", "Your shares: "), "in Groww, open Profile, Reports, Holdings and download ",
                 tag("b", "Stocks - Holdings Statement"), ". For Zerodha, open Portfolio, Holdings in Console and "
                 "click ", tag("b", "Download: XLSX"), ". Upload a new one whenever you buy or sell."]]),
            _form("/upload", _files_field(), button="Upload")),
        stopped and tag("p", "No longer tracked: ",
                        [[", " if i else None, tag("a", symbol, href=stock_url(symbol))]
                         for i, symbol in enumerate(stopped)]))


def _about(item, result):
    """The first cell of a stock's line on the home page."""
    return [tag("a", result.name if result else item.name or item.symbol, href=stock_url(item.symbol)),
            tag("small", item.symbol),
            result and [tag("p", line) for line in [*_needed(item, result), *result.message[:1]]],
            tag("p", "Some recent headlines sound serious.") if result and result.serious_news else None]


def _owned(rows, held, sources):
    """The stocks you own, with the most valuable ones first."""
    worth = {item.symbol: holdings.worth(held[item.symbol], result) for item, result in rows}
    total = sum(now.value or 0 for now in worth.values())
    lines = []
    for item, result in sorted(rows, key=lambda row: worth[row[0].symbol].value or 0, reverse=True):
        now, shares = worth[item.symbol], holdings.count(held[item.symbol].shares)
        why = holdings.outdated(held[item.symbol], result)
        gain = "Not known" if now.gain is None else _badge(
            f"{'Up' if now.gain > 0 else 'Down'} {holdings.rupees(abs(now.gain))} ({abs(now.percent)}%)",
            "good" if now.gain > 0 else "bad") if round(now.gain) else "None"
        lines.append((_about(item, result), result, [
            [holdings.rupees(now.value), tag("p", f"{shares} at {holdings.rupees(now.price, 2)} {now.where}")]
            if now.value else ["Not known", tag("p", f"{shares}. {why}" if why else shares)],
            gain, f"{now.value / total:.0%}" if now.value else None]))
    return [
        tag("h2", "Stocks you own"),
        tag("p", holdings.summary({symbol: held[symbol] for symbol in worth}, {
            item.symbol: result for item, result in rows})),
        _results("Stock", lines, [("What to do", "own")], ("Worth now", "Gain or loss", "Share of total")),
        [tag("p", f"From your {broker} file of {_day(source.day)}.", source.left_out and (
            f" Not counted, because they aren't shares of companies on NSE: {', '.join(source.left_out)}."),
            class_="muted") for broker, source in sources.items() if broker != holdings.TYPED]]


def _needed(stock, result):
    """Lines that say why a stock has no rating or no call. What's missing is added on its own page."""
    missing, reasons = report.needed(stock, result)
    return [[tag("a", f"Add its {missing}", href=stock_url(stock.symbol)), " to rate it."]] if missing else reasons


def _status(last, busy):
    if busy:
        text = BUSY
    elif last:
        text = f"Last checked on {datetime.fromisoformat(last['finished']):%d %b %Y at %H:%M}. "
    else:
        text = None
    problems = [*last.get("failed", []), *last.get("warnings", [])]
    return [tag("div", tag("p", text, f"They're checked again every morning at {CHECK_HOUR}:00."),
                None if busy else _form("/check", button="Check now"), class_="status"),
            tag("div", _list(problems), tag("p", "Missing files, your key and the morning email are in ",
                                            tag("a", "Settings", href="/settings"), "."),
                class_="notice") if problems else None]


def _changes(changes):
    if not changes:
        return tag("p", "None.")
    return _list([[f"{_day(result.day)}, ", tag("a", result.name, href=stock_url(result.symbol, result.day)),
                   f": {text}"] for result, text in changes])


def _add_form(title, listed, text):
    """The suggestions have no label of their own, because Firefox would show only that, without the symbol."""
    return tag("section", tag("h2", title),
               _form("/add", _field("Company name or NSE symbol", name="company", value=text, list="companies",
                                    required=""), button="Add"),
               tag("datalist", [tag("option", value=companies.label(company)) for company in listed], id="companies"))


def choices(text, found, listed, problem, typed):
    """Asks which company `text` means. `found` has the ones that are like it, the best first."""
    if len(found) > 1:
        title, about = "Which company is it?", f"These are the closest to \u201c{text}\u201d. Pick one to add it."
    elif found:
        title, about = "Is it this one?", f"This is the closest to \u201c{text}\u201d. Pick it to add it."
    else:
        title, about = "No company found", (f"None has a name like \u201c{text}\u201d. Check the spelling, or type "
                                            "only part of it.")
    more = len(found) - MAX_CHOICES
    buttons = [tag("button", company.name, " ", tag(
        "small", company.symbol, company.former and f", formerly {', '.join(company.former)}"),
        name="company", value=companies.label(company)) for company in found[:MAX_CHOICES]]
    return _page(
        title,
        _problem(problem),
        tag("p", about),
        found and _form("/add", tag("ul", [tag("li", button) for button in buttons], class_="choices")),
        tag("p", f"And {more} more. Type more of the name to find the others.") if more > 0 else None,
        _add_form("Try another name", listed, text),
        tag("details", tag("summary", "Add it by hand"),
            tag("p", "If a company was listed only recently, it may not be known here yet."),
            _form(f"/add?{urlencode({'company': text})}",
                  _field("NSE symbol", "Like HDFCBANK.", name="symbol", value=typed.get("symbol"), required="",
                         autocomplete="off"),
                  _field("Company name", "In full, like HDFC Bank Limited. News and announcements are found by it.",
                         name="name", value=typed.get("name"), autocomplete="off"),
                  button="Add"),
            open="" if problem or not found else None))


def find(listed, tracked, problem):
    """`listed` has every companies.Company, and `tracked` the symbols of your stocks."""
    sectors = defaultdict(list)
    for company in listed:
        if company.sector:
            sectors[SECTORS.get(company.sector, company.sector)].append(company)
    return _page(
        "Find stocks",
        _problem(problem),
        tag("section", tag("h2", "Strong companies"),
            tag("p", f"These lists on Screener use tests like the ones here: sales and profit that grew more than "
                     f"{GROWTH_STRONG:.0%} a year over 5 years, a return on capital above {ROCE_STRONG:.0%}, and "
                     f"little debt. They leave out companies worth less than \u20b9{WORTH:,} crore."),
            _list([
                _screen("All of them"),
                [_screen("The ones whose price has dropped", f"Down from 52w high > {DROPPED}"),
                 f", by more than {DROPPED}% from its highest in the last year"],
                [_screen("The ones that cost less than usual", "Price to Earning < Historical PE 5Years"),
                 ", so their P/E is lower than it normally was in the last 5 years"]]),
            tag("p", "Open one and sign in (a free account is enough). Then open each company you like, click ",
                tag("b", "Export to Excel"), ", and upload all the files here together. The companies are added to "
                "your stocks and rated."),
            _form("/upload", _files_field(), button="Upload"),
            tag("p", "A company can be in a list and still not be rated Strong here, for example because little of "
                     "its profit arrives as cash. Banks aren't in the lists, because they run on borrowed money. "
                     "Pick those below.", class_="muted")),
        tag("section", tag("h2", "Large companies"),
            tag("p", "Tick the ones you want to follow. You get their news and what investors say straight away, and "
                     "prices for up to 25 stocks a day if your key is in Settings. To have one rated, add its "
                     "Screener export on its page."),
            _form("/find", [
                tag("fieldset", tag("legend", sector), tag("div", [
                    _tick_box(company, company.symbol in tracked)
                    for company in sorted(sectors[sector], key=lambda company: _short_name(company).lower())],
                    class_="ticks"))
                for sector in sorted(sectors)], button="Add the ones you ticked")))


def _screen(text, *more):
    """A link to a search on Screener for strong companies that pass `more` tests too."""
    query = {"sort": "", "order": "", "source": "", "query": " AND ".join((*STRONG_ONES, *more))}
    return _outside(text, f"{SCREENER}/screen/raw/?{urlencode(query)}")


def _tick_box(company, tracked):
    added = "" if tracked else None
    return tag("label", tag("input", type="checkbox", name=company.symbol, checked=added, disabled=added),
               tag("span", _short_name(company), [" ", tag("small", "added")] if tracked else None))


def _short_name(company):
    return re.sub(r"^The | (Limited|Ltd\.?)$", "", company.name)


def record(found, odd):
    """Both come from record.read."""
    longest = max((line.weeks for lines in found.values() for line in lines), default=0)
    if longest:
        intro = [
            tag("p", "Did the calls help? This is how your stocks did while each call stood, next to a fund that "
                     "simply holds India's 500 largest companies (the Nifty 500), over the same weeks. Dividends are "
                     "included in both, but costs and taxes aren't."),
            tag("p", "Green means the call helped: a \u201cBuy\u201d that did better than the fund, or an "
                     "\u201cAvoid\u201d that did worse. If most of them aren't green after a few years, an index fund "
                     "is the simpler choice."),
            longest < ENOUGH_WEEKS and tag(
                "p", f"The longest line below covers only {longest} week{'s' if longest > 1 else ''}. That says "
                     "little, because prices swing a lot in the short run. Wait at least a year before you judge the "
                     "calls.", class_="notice")]
    else:
        intro = [
            tag("p", "There's nothing to show yet. Later you'll see here whether the calls helped: how your stocks "
                     "did after each one, next to an index fund."),
            tag("p", "A stock appears about a week after its first \u201cBuy\u201d, \u201cWait\u201d or "
                     "\u201cAvoid\u201d. For that it needs its Screener export. It also needs prices, for which you "
                     "add a free key in ", tag("a", "Settings", href="/settings"), ".")]
    return _page(
        "Track record", *intro, [_call_record(call, lines) for call, lines in found.items() if lines],
        odd and [tag("h2", "Not counted"),
                 tag("p", "In these weeks the price moved so much that it may have been a bonus, split or demerger. "
                          "If it was a real loss or gain, take it into account yourself."),
                 _list(f"{name}: {_signed(change)} in the week to {day:%d %b %Y}" for name, day, change in odd)])


def _call_record(call, lines):
    changes = [(percent_change(1, line.stock), percent_change(1, line.fund)) for line in lines]
    summary = None
    if len(lines) > 1:
        stock, fund = (percent_change(len(lines), sum(amounts)) for amounts in (
            [line.stock for line in lines], [line.fund for line in lines]))
        count, hoped = ((sum(stock < fund for stock, fund in changes), "worse") if call == "Avoid" else
                        (sum(stock > fund for stock, fund in changes), "better"))
        summary = (f" {count} of {len(lines)} did {hoped} than the fund. On average they changed by {_signed(stock)}, "
                   f"and the fund by {_signed(fund)}.")
    return [
        tag("h2", call),
        tag("p", f"If you own the stock, this call reads {IF_OWNED[call]}.", summary),
        _table(("Stock", "Against the fund", "Change", "Fund", "Weeks", "From"), [
            tag("tr", [tag("td", cell) for cell in (
                tag("a", line.name, href=stock_url(line.symbol)), _difference(stock - fund, call), _signed(stock),
                _signed(fund), line.weeks, _day(str(line.start)))])
            for line, (stock, fund) in zip(lines, changes)])]


def _signed(change):
    return f"{change:+d}%" if change else "0%"


def _difference(points, call):
    if not points:
        return "The same"
    tone = "plain" if call == "Wait" else "good" if (points > 0) == (call == "Buy") else "bad"
    return _badge(f"{abs(points)} point{'s' if abs(points) > 1 else ''} {'better' if points > 0 else 'worse'}", tone)


def stock(symbol, item, result, found, thread, history, bank, sources, busy, problem, typed):
    """`item` is its report.Stock, or None if you've stopped tracking it. `history` has every Report, newest first.

    `found` comes from news.find, or is None if `result` isn't the latest. `thread` comes from forum.find, `bank` is its
    banks.BankFigures, if any, and `sources` comes from holdings.read.
    """
    past = result and result.day != history[0].day
    editable = item and not past
    held = holdings.owned(sources) if editable else {}
    files = editable and _files(symbol, item)
    bank_form = editable and _bank_form(symbol, item, result, bank, typed)
    bank_first = result and report.is_unrated_bank(result)
    return _page(
        result.name if result else item.name or symbol,
        _problem(problem),
        tag("p", symbol, f". Checked on {_day(result.day)}." if result else None,
            f" Based on {result.export}." if result and result.export else None, class_="muted"),
        busy and tag("p", BUSY, class_="notice"),
        past and tag("p", "This is a past result. ", tag("a", "See the latest one", href=stock_url(symbol)), ".",
                     class_="notice"),
        not item and tag("p", "You've stopped tracking this stock. To start again, ",
                         tag("a", "add it", href="/"), ".", class_="notice"),
        symbol in held and tag("p", holdings.describe(held[symbol], result)),
        files if editable and not item.export else None,
        bank_form if bank_first else None,
        _result(result, found, editable and _opinions(symbol, thread, typed), holdings.calls(symbol, held))
        if result else tag("p", "It hasn't been checked yet."),
        history and [tag("h2", "Past results"), tag("div", _results("Day", [
            (tag("a", tag("time", _day(old.day)), href=stock_url(symbol, old.day)), old, [_latest_price(old)])
            for old in history], holdings.calls("", {})), class_="history")],
        files if editable and item.export else None,
        None if bank_first else bank_form,
        editable and _shares_form(symbol, held.get(symbol), sources, typed),
        editable and tag("details", tag("summary", "Stop tracking"),
                         tag("p", "This deletes its Screener export and the number of shares you own. Its past "
                                  "results stay."),
                         _form(f"{stock_url(symbol)}/remove", button=f"Stop tracking {symbol}")))


def _result(result, found, opinions, calls):
    calls = (*((label, getattr(result, call)) for label, call in calls), ("Business", result.business),
             ("Price", result.price or "Unknown"))
    details = [*result.areas, *((name, "", detail) for name, detail in (
        ("Price", result.price_detail), ("Dip", result.dip)) if detail)]
    return [
        tag("dl", [tag("div", tag("dt", label), tag("dd", _badge(text))) for label, text in calls], class_="calls")
        if result.business != "Not rated" else None,
        [tag("p", line, class_="message") for line in result.message],
        tag("p", result.held_back) if result.held_back else None,
        tag("p", "Some recent headlines sound serious. Read them before you act.") if result.serious_news else None,
        [tag("p", note, class_="notice") for note in result.notes],
        [tag("h2", "Fundamentals and price" if result.areas or result.charts else "Price"),
         _charts(result),
         tag("div", tag("table", tag("tbody", [
             tag("tr", tag("th", name), tag("td", rating and _badge(rating)), tag("td", detail))
             for name, rating, detail in details])), class_="wide") if details else None,
         _numbers(result)] if details or result.charts else None,
        tag("h2", "Red flags"),
        _linked(result.flags) if result.flags else
        tag("p", "None found so far, but the checks aren't complete." if result.unchecked else "None found."),
        [tag("h2", "Worth a look"), _linked(result.look)] if result.look else None,
        _news(found),
        opinions or None,
        found and [tag("h2", "Look further"), _linked((item.text, item.link) for item in found.further)],
        tag("h2", "What was checked"),
        _list(result.checked) if result.checked else None,
        [tag("h3", "Not checked"), _list(result.unchecked)] if result.unchecked else None]


def _charts(result):
    figures = [_bars(result.years, *chart) for chart in result.charts]
    if len(result.closes) > 1:
        figures.append(_line(result.closes, _day(result.close_day)))
    return tag("div", figures, class_="charts") if figures else None


def _bars(years, title, unit, amounts):
    """A bar for each year, from the first amount that's known to the last one."""
    known = [(i, amount) for i, amount in enumerate(amounts) if amount is not None]
    (first, _), (last, latest) = known[0], known[-1]
    top, bottom = (pick(0, *(amount for _, amount in known)) for pick in (max, min))
    scale = 100 / (top - bottom or 1)
    zero, width = f"{top * scale:.1f}", 10 * (last - first + 1)
    bars = [tag("rect", tag("title", f"{years[i]}: {_amount(amount, unit)}"), x=10 * (i - first) + 1,
                y=f"{(top - max(0, amount)) * scale:.1f}", width=8, height=f"{abs(amount) * scale:.1f}",
                class_="loss" if amount < 0 else None) for i, amount in known]
    return _chart(title, _amount(latest, unit), width, [bars, tag("line", x1=0, x2=width, y1=zero, y2=zero)],
                  years[first], years[last])


def _line(closes, last_day):
    """A line between the lowest and the highest price."""
    low, high = min(closes), max(closes)
    points = " ".join(f"{i},{100 * (high - close) / (high - low or 1):.1f}" for i, close in enumerate(closes))
    fall = -percent_change(high, closes[-1])
    return _chart("Weekly price", f"{fall}% below its highest" if fall else "at its highest", len(closes) - 1,
                  tag("polyline", points=points), f"{len(closes) - 1} weeks ago", last_day)


def _chart(title, latest, width, drawing, start, end):
    return tag("figure", tag("figcaption", title, " ", tag("strong", latest)),
               tag("svg", drawing, viewBox=f"0 0 {width} 100", preserveAspectRatio="none", aria_hidden="true"),
               tag("p", tag("span", start), " ", tag("span", end)))


def _amount(amount, unit=""):
    return f"{holdings.rupees(amount, 0 if abs(amount) >= 100 else 2)} {unit}".strip()


def _numbers(result):
    if not result.charts:
        return None
    titles = [f"{title} ({unit})" if unit else title for title, unit, _ in result.charts]
    lines = [tag("tr", tag("th", year), [tag("td", "\u2013" if amount is None else _amount(amount))
                                         for amount in amounts])
             for year, *amounts in zip(result.years, *(amounts for _, _, amounts in result.charts))]
    return tag("details", tag("summary", "The numbers behind the charts"),
               tag("p", "\u201cLatest\u201d is the last four quarters, or the latest price."),
               _table(("Year to", *titles), lines[::-1]))


def _news(found):
    if not found:
        return [tag("h2", "News"), tag("p", "Headlines and forum posts aren't kept with past results.")]
    return [
        tag("h2", "News"),
        [tag("h3", "May be serious"), _linked((item.text, item.link) for item in found.serious),
         found.other and tag("h3", "Other")] if found.serious else None,
        _linked((item.text, item.link) for item in found.other) if found.other else None,
        tag("p", f"And {found.more} more.") if found.more else None,
        None if found.serious or found.other else tag("p", "No headline names it."),
        tag("p", f"{found.covered}.", class_="muted")]


def _opinions(symbol, thread, typed):
    """`thread` is a forum.Thread, or None if the forum hasn't been checked for this stock yet."""
    title = tag("h2", "What investors say")
    if not thread:
        return [title, tag("p", "Its thread on ValuePickr, a forum for long-term investors, hasn't been read yet.")]
    return [
        title,
        tag("p", _outside(thread.title, thread.link), " on ValuePickr, a forum for long-term investors. ",
            thread.activity) if thread.title else
        tag("p", "No thread about it was found on ValuePickr, a forum for long-term investors."),
        [_list([_outside(f"{_day(day)}, {author}", link), f"{_likes(likes)}: {text}"]
               for day, author, likes, text, link in thread.posts),
         tag("p", "These are opinions, not facts, and they never change the call. They're shortened from posts by "
                  "ValuePickr's members, shared under ", _outside("CC BY-NC-SA 3.0", forum.LICENCE), ".",
             class_="muted")] if thread.posts else None,
        tag("details", tag("summary", "Wrong thread?" if thread.title else "Know its thread?"),
            tag("p", "Find the right one with ",
                _outside("ValuePickr's search", forum.search_link(symbol, thread.company)), " and paste its address "
                "here. Leave this empty to have it found by the company's name."),
            _form(f"{stock_url(symbol)}/thread", _field("Address of the thread", name="address", autocomplete="off",
                                                        value=typed.get("address")), button="Save"),
            open="" if "address" in typed else None)]


def _likes(count):
    return f" ({count} like{'' if count == 1 else 's'})" if count else ""


def _files(symbol, item):
    return tag(
        "section",
        tag("h2", "Update its files" if item.export else "Add its Screener export to rate its fundamentals"),
        None if item.export else
        tag("p", "Banks can be rated, but NBFCs, insurers and other financial companies can't yet."),
        _list([
            ["Screener export, for its fundamentals: open ",
             _outside(f"{symbol} on Screener", f"{SCREENER}/company/{quote(symbol, safe='')}/"),
             ", sign in (a free account is enough) and click ", tag("b", "Export to Excel"),
             ". Get a new one after each quarter's results."],
            ["NSE filings, for the red-flag checks: on ", _outside("NSE's Announcements page", ANNOUNCEMENTS),
             ", pick ", tag("b", "Equity"), ", type the company, choose ", tag("b", "1Y"), " and click ",
             tag("b", "Download (.csv)"), ". Get a new one every month."]]),
        _form(f"{stock_url(symbol)}/files", _files_field(), button="Upload"))


def _bank_form(symbol, item, result, bank, typed):
    """Only for a bank, or for a company that couldn't be rated with its export, because it may be one."""
    unrated = result and (report.is_unrated_bank(result) or item.export and result.business == "Not rated")
    needed = "quarter" in typed or unrated and not bank
    if not needed and not bank:
        return None
    saved = bank and (f"Saved now, for the quarter to {bank.quarter_end:%d %b %Y}: gross NPA {bank.gross_npa}%, "
                      f"net NPA {bank.net_npa}%, total capital ratio {bank.capital_ratio}%.")
    percent = {"type": "number", "min": 0, "max": 100, "step": "any", "required": ""}
    return tag(
        "details", tag("summary", "Bank figures"),
        tag("p", "Only a bank needs these, and it isn't rated without them. Copy them from its latest quarterly "
                 "results release."),
        tag("p", saved) if saved else None,
        _form(f"{stock_url(symbol)}/bank",
              _field("Quarter", "Q2FY27 is July to September 2026.", name="quarter", value=typed.get("quarter"),
                     required="", autocomplete="off"),
              _field("Gross NPA, %", name="gross_npa", value=typed.get("gross_npa"), **percent),
              _field("Net NPA, %", name="net_npa", value=typed.get("net_npa"), **percent),
              _field("Total capital ratio, %", name="capital_ratio", value=typed.get("capital_ratio"), **percent),
              button="Save"),
        open="" if needed else None)


def _shares_form(symbol, holding, sources, typed):
    files = [f"{broker} file of {_day(source.day)}" for broker, source in sources.items()
             if broker != holdings.TYPED and symbol in source.held]
    saved = {"shares": holding.shares, "average": holding.average} if holding else {}
    # No thousands separators here, because browsers don't accept them in a number box.
    shown = {name: f"{amount:.4f}".rstrip("0").rstrip(".") for name, amount in saved.items() if amount} | typed
    amount = {"type": "number", "min": 0, "step": "any"}
    return tag(
        "details", tag("summary", "Your shares"),
        tag("p", f"From your {' and your '.join(files)}. What you save here replaces that, until you upload a newer "
                 "file.") if files else None,
        tag("p", "Change these after you buy or sell, and after a split or a bonus issue. Leave both empty if you own "
                 "none."),
        _form(f"{stock_url(symbol)}/holding",
              _field("How many you own", name="shares", value=shown.get("shares"), **amount),
              _field("Average price you paid, \u20b9", "Your broker shows it. Without it, you don't see your gain or "
                     "loss.", name="average", value=shown.get("average"), **amount),
              button="Save"),
        open="" if "shares" in typed else None)


def settings(has_key, index_day, list_day, pledge_day, account, sent, done, problem, typed):
    """The days are those of the saved NSE files, or None if there isn't one.

    `account` is the mail.Account that sends the morning email, if any, and `sent` is when the last one was sent.
    `done` is what a form just did, if it did something.
    """
    files = (
        ("Index figures", "P/E and P/B of each sector", index_day, "Every month", _outside("All Reports", ALL_REPORTS),
         "Daily Snapshot (csv)"),
        ("Nifty 500 list", "Which sector each stock is in", list_day, "Twice a year",
         _outside("Nifty 500 page", NIFTY_500), "Download List of Nifty 500 Stocks (.csv)"),
        ("Pledged shares", "Whether promoters have pledged their shares", pledge_day, "Every 3 months",
         _outside("Pledged Data", PLEDGED_DATA), "Download (.csv)"))
    titles = ("File", "What it's for", "Saved", "Get a new one", "Where")
    return _page(
        "Settings",
        _problem(problem),
        done == "saved" and tag("p", "Saved. Your stocks are being checked with it now.", class_="notice"),
        done == "sent" and account and tag("p", f"Sent to {account.to}. If it isn't there in a few minutes, look in "
                                                "your spam folder.", class_="notice"),
        done == "stopped" and tag("p", "You won't get any more emails, and your password is deleted.", class_="notice"),
        tag("section", tag("h2", "Daily prices"),
            tag("p", "Your key is saved. Paste a new one to replace it." if has_key else
                ["A free ", _outside("Alpha Vantage key", ALPHA_VANTAGE),
                 " gets the latest prices for up to 25 stocks a day, which the dip check needs."]),
            _form("/settings/key", _field("Alpha Vantage key", name="key", type="password", required="",
                                          autocomplete="off"), button="Save")),
        tag("section", tag("h2", "NSE files for all your stocks"),
            tag("p", "NSE doesn't allow automated downloads, so download these yourself and upload them here with the "
                     "names NSE gave them. Each company's filings go here too, or on its own page."),
            _table(titles, [
                tag("tr", tag("td", name), tag("td", use),
                    tag("td", tag("time", f"{day:%d %b %Y}") if day else _badge("Not saved")), tag("td", often),
                    tag("td", link, ": ", tag("b", button)))
                for name, use, day, often, link, button in files]),
            _form("/settings/files", _files_field(), button="Upload")),
        tag("section", tag("h2", "Morning email"),
            tag("p", f"Sent to {account.to} every morning, after the check at {CHECK_HOUR}:00."
                     f"{f' The last one was sent on {sent:%d %b %Y at %H:%M}.' if sent else ''}") if account else
            tag("p", f"Get an email every morning, after the check at {CHECK_HOUR}:00, with what's new and where each "
                     "of your stocks stands. It's sent from your own mail account, so only your mail provider sees "
                     "it."),
            [_form("/settings/stop", button="Stop these emails"),
             tag("details", tag("summary", "Change the account or where it goes"), _email_form(account, typed),
                 open="" if "address" in typed else None)] if account else _email_form(account, typed)))


def _email_form(account, typed):
    """Never shows the saved password, and asks for it again each time, so nobody can send it to another server."""
    shown = (account._asdict() if account else {"server": mail.SERVER, "port": mail.PORT}) | typed
    return [
        tag("p", "Gmail doesn't accept your normal password here. Turn on 2-Step Verification in your Google account, "
                 "then make an ", _outside("app password", APP_PASSWORDS), " and paste it below."),
        tag("p", "An app password can open your whole mailbox. It's kept in this program's data folder and only sent "
                 "to your mail server, but you may prefer to make a separate Gmail account just for sending these."),
        _form("/settings/email",
              _field("Your email address", name="address", type="email", required="", value=shown.get("address")),
              _field("App password", name="password", type="password", required="", autocomplete="off"),
              _field("Send it to", "Leave this empty to send it to the same address.", name="to", type="email",
                     value=shown.get("to")),
              tag("details", tag("summary", "Not using Gmail?"),
                  tag("p", "Yahoo's server is smtp.mail.yahoo.com, and iCloud's is smtp.mail.me.com with port 587. "
                           "Both need an app password too. An Outlook.com or Hotmail address can receive this email, "
                           "but can't send it, because Microsoft doesn't take passwords from other programs."),
                  _field("Mail server", name="server", value=shown.get("server"), autocomplete="off"),
                  _field("Port", name="port", type="number", min=1, max=65535, value=shown.get("port")),
                  open=None if shown.get("server") in ("", mail.SERVER) else ""),
              button="Send one now and save")]
