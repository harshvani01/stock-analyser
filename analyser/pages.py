"""The web page's HTML. It uses no JavaScript.

`tag` escapes everything except Html, so text from headlines, files and forms can't add markup of its own.
"""
from datetime import date, datetime
from html import escape
from urllib.parse import quote, urlencode

from . import companies, forum
from .daily import CHECK_HOUR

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


def _badge(text):
    tone = "good" if text in GOOD else "bad" if text in BAD else "plain"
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
               tag("header", tag("a", "Stock analyser", href="/"), tag("a", "Settings", href="/settings")),
               tag("main", tag("h1", title), [part for part in parts if part]),
               tag("footer", "For your own research, not investment advice. Announcements are from RBI and SEBI, "
                             "headlines from BusinessLine, prices from Alpha Vantage and mfapi.in, what investors say "
                             "from ValuePickr, and company names from FinanceDatabase."))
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


def _results(first_title, rows):
    """A table with a line for each (first cell, report.Report or None)."""
    titles = (first_title, "If you own it", "If you're watching", "Business", "Price", "Last close", "Red flags")
    lines = []
    for first, result in rows:
        if not result:
            lines.append(tag("tr", tag("td", first), tag("td", "Not checked yet", colspan=len(titles) - 1)))
            continue
        close = "Not known"
        if result.close:
            close = f"\u20b9{result.close:,.2f} on {date.fromisoformat(result.close_day):%d %b}"
        flags = str(len(result.flags)) if result.flags else "None so far" if result.unchecked else "None"
        calls = (result.own, result.watch, result.business, result.price or "Unknown")
        lines.append(tag(
            "tr", tag("td", first),
            tag("td", _badge("Not rated"), colspan=len(calls)) if result.business == "Not rated" else
            [tag("td", _badge(text)) for text in calls],
            tag("td", close), tag("td", tag("span", flags, class_="badge bad" if result.flags else None))))
    head = tag("thead", tag("tr", [tag("th", title) for title in titles]))
    return tag("div", tag("table", head, tag("tbody", lines)), class_="wide")


def home(rows, changes, stopped, listed, last, busy, problem, typed):
    """`rows` are (report.Stock, its latest Report or None). `stopped` are the symbols you no longer track.

    `listed` has every companies.Company, and `last` comes from daily.DailyCheck.
    """
    stocks = [([tag("a", result.name if result else stock.name or stock.symbol, href=stock_url(stock.symbol)),
                tag("small", stock.symbol),
                result and [tag("p", line) for line in [*_needed(stock, result), *result.message[:1]]],
                tag("p", "Some recent headlines sound serious.") if result and result.serious_news else None], result)
              for stock, result in rows]
    return _page(
        "Your stocks",
        _problem(problem),
        rows and _status(last, busy),
        _results("Stock", stocks) if rows else tag("p", "You aren't tracking any stocks yet. Add the first one below."),
        rows and [tag("h2", "Changes in the last 7 days"), _changes(changes)],
        _add_form("Add a stock", listed, typed.get("company")),
        tag("section", tag("h2", "Add or update several at once"),
            tag("p", "Open each company on ", _outside("Screener", SCREENER), ", sign in (a free account is enough) "
                     "and click ", tag("b", "Export to Excel"), ". Then upload all the files here. New companies are "
                     "added, and the ones you already have get their latest figures."),
            _form("/upload", _files_field(), button="Upload")),
        stopped and tag("p", "No longer tracked: ",
                        [[", " if i else None, tag("a", symbol, href=stock_url(symbol))]
                         for i, symbol in enumerate(stopped)]))


def _is_unrated_bank(result):
    """Goes by the name, because every bank on NSE has this word in its name and no other company does."""
    return result.business == "Not rated" and "bank" in result.name.lower().split()


def _needed(stock, result):
    """Lines that say why a stock has no rating or no call. What's missing is added on its own page."""
    if result.business == "Not rated" and not stock.export:
        missing = "Screener export"
    elif _is_unrated_bank(result) and result.export:
        missing = "bank figures"
    else:
        return result.notes if result.watch in ("Not rated", "No call") else []
    return [[tag("a", f"Add its {missing}", href=stock_url(stock.symbol)), " to rate it."]]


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
            tag("div", _list(problems), tag("p", "Add missing files and your key in ",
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


def stock(symbol, item, result, found, thread, history, bank, busy, problem, typed):
    """`item` is its report.Stock, or None if you've stopped tracking it. `history` has every Report, newest first.

    `found` comes from news.find, or is None if `result` isn't the latest. `thread` comes from forum.find, and `bank`
    is its banks.BankFigures, if any.
    """
    past = result and result.day != history[0].day
    editable = item and not past
    files = editable and _files(symbol, item)
    bank_form = editable and _bank_form(symbol, item, result, bank, typed)
    bank_first = result and _is_unrated_bank(result)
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
        files if editable and not item.export else None,
        bank_form if bank_first else None,
        _result(result, found, editable and _opinions(symbol, thread, typed)) if result else
        tag("p", "It hasn't been checked yet."),
        history and [tag("h2", "Past results"), tag("div", _results("Day", [
            (tag("a", tag("time", _day(old.day)), href=stock_url(symbol, old.day)), old) for old in history]),
            class_="history")],
        files if editable and item.export else None,
        None if bank_first else bank_form,
        editable and tag("details", tag("summary", "Stop tracking"),
                         tag("p", "This deletes its Screener export. Its past results stay."),
                         _form(f"{stock_url(symbol)}/remove", button=f"Stop tracking {symbol}")))


def _result(result, found, opinions):
    calls = (("If you own it", result.own), ("If you're watching", result.watch), ("Business", result.business),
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
        [tag("h2", "Fundamentals and price" if result.areas else "Price"), tag("div", tag("table", tag("tbody", [
            tag("tr", tag("th", name), tag("td", rating and _badge(rating)), tag("td", detail))
            for name, rating, detail in details])), class_="wide")] if details else None,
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
    unrated = result and (_is_unrated_bank(result) or item.export and result.business == "Not rated")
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


def settings(has_key, index_day, list_day, pledge_day, saved, problem):
    """The days are those of the saved NSE files, or None if there isn't one."""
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
        saved and tag("p", "Saved. Your stocks are being checked with it now.", class_="notice"),
        tag("section", tag("h2", "Daily prices"),
            tag("p", "Your key is saved. Paste a new one to replace it." if has_key else
                ["A free ", _outside("Alpha Vantage key", ALPHA_VANTAGE),
                 " gets the latest prices for up to 25 stocks a day, which the dip check needs."]),
            _form("/settings/key", _field("Alpha Vantage key", name="key", type="password", required="",
                                          autocomplete="off"), button="Save")),
        tag("section", tag("h2", "NSE files for all your stocks"),
            tag("p", "NSE doesn't allow automated downloads, so download these yourself and upload them here with the "
                     "names NSE gave them. Each company's filings go here too, or on its own page."),
            tag("div", tag("table", tag("thead", tag("tr", [tag("th", title) for title in titles])), tag("tbody", [
                tag("tr", tag("td", name), tag("td", use),
                    tag("td", tag("time", f"{day:%d %b %Y}") if day else _badge("Not saved")), tag("td", often),
                    tag("td", link, ": ", tag("b", button)))
                for name, use, day, often, link, button in files])), class_="wide"),
            _form("/settings/files", _files_field(), button="Upload")))
