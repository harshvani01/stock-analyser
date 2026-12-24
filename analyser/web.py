"""The web page, where you add stocks, see their results and have them checked every morning.

It has no login, so run it only where nobody else can reach it.
"""
import argparse
import os
import re
import signal
import sys
import threading
import traceback
from datetime import date, timedelta
from email.parser import BytesParser
from email.policy import HTTP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from . import banks, forum, market, news, pages, redflags, report, uploads
from .__main__ import DEFAULT_DATA
from .daily import DailyCheck
from .files import save
from .uploads import Mistake

MAX_UPLOAD = 20_000_000  # bytes, for everything in one form
MAX_MATCHES = 10  # companies to list when what you typed fits more than one
STYLE = Path(__file__).with_name("style.css")
HEADERS = {
    "Content-Type": "text/html; charset=utf-8",
    "Content-Security-Policy": "default-src 'none'; style-src 'self'; form-action 'self'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
}


class NotFound(Exception):
    pass


def _page(status, html):
    return status, HEADERS, html.encode("utf-8", "replace")


def _is_allowed(method, headers):
    """Whether a request could come from this page. With no login, other websites you visit could send some too."""
    host, origin = headers.get("Host", ""), headers.get("Origin")
    try:
        name = urlsplit(f"//{host}").hostname or ""
        if "." in name and not name.endswith(".local"):
            ip_address(name)  # raises an error for a website's name, which could be made to point to this computer
        return name != "" and (method == "GET" or origin is None or urlsplit(origin).netloc == host)
    except ValueError:
        return False


def read_form(content_type, body):
    """({field: text}, [(file name, content)]) from a form's multipart body."""
    header = b"Content-Type: " + content_type.encode("latin-1", "replace") + b"\r\n\r\n"
    typed, files = {}, []
    for part in BytesParser(policy=HTTP).parsebytes(header + body).iter_parts():
        content, file_name = part.get_payload(decode=True) or b"", part.get_filename()
        if file_name:
            files.append((file_name, content))
        elif file_name is None:  # it's empty for a file box you didn't use
            name = part.get_param("name", header="content-disposition")
            typed[name] = " ".join(content.decode("utf-8", "replace").split())
    return typed, files


class Site:
    """Answers requests. `check` is a daily.DailyCheck."""

    def __init__(self, data, check):
        self.data, self.check = data, check
        self._saving = threading.Lock()

    def respond(self, method, target, headers, body=b""):
        """(status, headers, content)"""
        try:
            if not _is_allowed(method, headers):
                return _page(403, pages.message("Not allowed", "Open this page as localhost, or with this computer's "
                                                               "name or IP address."))
            url = urlsplit(target)
            parts, query = [unquote(part) for part in url.path.split("/")[1:]], parse_qs(url.query, True)
            if parts == ["style.css"]:
                return 200, {"Content-Type": "text/css; charset=utf-8", "Cache-Control": "no-cache"}, STYLE.read_bytes()

            problem, typed = None, {}
            if method == "POST":
                typed, files = read_form(headers.get("Content-Type", ""), body)
                try:
                    with self._saving:
                        return 303, {"Location": self._save(parts, typed, files)}, b""
                except Mistake as mistake:
                    problem = str(mistake)
            page = self._show(parts, query, problem, typed)
            if "checking" in query and not problem:
                if not self.check.busy:
                    return 303, {"Location": url.path}, b""
                page = pages.checking()
            return _page(400 if problem else 200, page)
        except NotFound:
            return _page(404, pages.message("Page not found", "There's nothing at this address."))
        except Exception:
            traceback.print_exc()
            return _page(500, pages.message("Something went wrong", "The program's own output says what it was."))

    def _save(self, parts, typed, files):
        """Does what a form asks for, and returns the page to show next."""
        match parts:
            case ["check"]:
                place = "/?checking"
            case ["add"]:
                stock = self._choose(typed, files)
                if files:
                    uploads.save_all(self.data, files, stock)
                report.add_stock(self.data, stock.symbol, stock.name)
                place = f"{pages.stock_url(stock.symbol)}?checking"
            case ["stock", symbol, "files"]:
                stock = self._tracked(symbol)
                uploads.save_all(self.data, files, stock)
                place = f"{pages.stock_url(stock.symbol)}?checking"
            case ["stock", symbol, "bank"]:
                stock = self._tracked(symbol)
                row = {column: typed.get(column, "") for column in banks.COLUMNS} | {"symbol": stock.symbol}
                try:
                    banks.add_figures(self.data / "banks.csv", row)
                except ValueError as error:
                    raise Mistake(f"Those figures weren't saved: {error}.") from None
                place = f"{pages.stock_url(stock.symbol)}?checking"
            case ["stock", symbol, "thread"]:
                stock = self._tracked(symbol)
                try:
                    forum.choose(self.data / "forum", stock.symbol, typed.get("address", ""))
                except ValueError as error:
                    raise Mistake(f"That isn't the address of a ValuePickr thread: {error}.") from None
                place = f"{pages.stock_url(stock.symbol)}?checking"
            case ["stock", symbol, "remove"]:
                report.remove_stock(self.data, self._tracked(symbol).symbol)
                return "/"
            case ["settings", "key"]:
                key = typed.get("key", "")
                if not re.fullmatch(r"[A-Za-z0-9]+", key):
                    raise Mistake("That isn't an Alpha Vantage key. Theirs have only letters and digits.")
                save(self.data / "alphavantage_key.txt", key)
                place = "/settings?saved"
            case ["settings", "files"]:
                uploads.save_all(self.data, files)
                place = "/settings?saved"
            case _:
                raise NotFound
        self.check.ask()
        return place

    def _show(self, parts, query, problem, typed):
        """A form's own address shows the page it's on, so reloading after a mistake works."""
        match parts:
            case ["" | "add" | "check"]:
                return self._home(problem, typed)
            case ["stock", symbol] | ["stock", symbol, "files" | "bank" | "thread" | "remove"]:
                return self._stock(symbol.upper(), query.get("day", [None])[0], problem, typed)
            case ["settings"] | ["settings", "key" | "files"]:
                return self._settings("saved" in query, problem)
        raise NotFound

    def _home(self, problem, typed):
        stocks = report.read_stocks(self.data)
        tracked = {stock.symbol for stock in stocks}
        latest = {symbol: report.read_report(self.data, symbol, day)
                  for symbol in tracked for day in report.saved_days(self.data, symbol)[:1]}
        return pages.home(
            [(stock, latest.get(stock.symbol)) for stock in stocks],
            report.changes(self.data, date.today() - timedelta(days=7)),
            [symbol for symbol in report.past_symbols(self.data) if symbol not in tracked],
            self._names(), self.check.last, self.check.busy, problem, typed)

    def _stock(self, symbol, day, problem, typed):
        stock = next((stock for stock in report.read_stocks(self.data) if stock.symbol == symbol), None)
        if not stock and symbol not in report.past_symbols(self.data):
            raise NotFound
        results = (report.read_report(self.data, symbol, saved) for saved in report.saved_days(self.data, symbol))
        history = [result for result in results if result]
        shown = next((result for result in history if day in (None, result.day)), None)
        if day and not shown:
            raise NotFound
        found, today = None, date.today()
        if shown and shown is history[0]:
            found = news.find(symbol, shown.name, news.read_saved(self.data / "news", today), today)
        try:
            bank = banks.read_banks(self.data / "banks.csv").get(symbol)
        except (OSError, ValueError):  # the home page says what's wrong with it
            bank = None
        thread = forum.find(self.data / "forum", symbol)
        return pages.stock(symbol, stock, shown, found, thread, history, bank, self.check.busy, problem, typed)

    def _settings(self, saved, problem):
        folder = self.data / "nse"
        try:
            index_day = market.index_ratios(folder)[0]
        except Exception:  # the home page says what's wrong with it
            index_day = None
        listed, pledges = folder / "ind_nifty500list.csv", redflags.read_saved(folder)[1]
        return pages.settings(
            (self.data / "alphavantage_key.txt").exists(), index_day,
            date.fromtimestamp(listed.stat().st_mtime) if listed.exists() else None,
            max((day for day, _ in pledges.values()), default=None), saved, problem)

    def _names(self):
        try:
            return market.company_names(self.data / "nse")
        except Exception:  # the home page says what's wrong with it
            return {}

    def _tracked(self, symbol):
        for stock in report.read_stocks(self.data):
            if stock.symbol == symbol.upper():
                return stock
        raise NotFound

    def _choose(self, typed, files):
        """The report.Stock to add. What was typed can be a symbol, or part of a name in the Nifty 500 list."""
        text, name, names = typed.get("stock", ""), typed.get("name", ""), self._names()
        symbol = text.upper()
        if text and not name and symbol not in names:
            matches = {other: full for other, full in names.items() if text.lower() in f"{other} {full}".lower()}
            if len(matches) == 1:
                symbol, = matches
            elif matches:
                listed = ", ".join(f"{other} ({full})" for other, full in list(matches.items())[:MAX_MATCHES])
                more = f" and {len(matches) - MAX_MATCHES} more" if len(matches) > MAX_MATCHES else ""
                raise Mistake(f"Type the symbol of the one you mean: {listed}{more}. "
                              "If it's none of these, type its company name too.")
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9&-]{0,19}", symbol):
            raise Mistake(f"\u201c{text}\u201d isn't an NSE symbol. They look like HDFCBANK or M&M, with no spaces.")
        tracked = {stock.symbol: stock for stock in report.read_stocks(self.data)}
        stock = tracked.get(symbol) or report.Stock(symbol, names.get(symbol, ""), None)
        if name:
            stock = stock._replace(name=name)
        if not stock.name and not stock.export and not any(uploads.is_workbook(content) for _, content in files):
            raise Mistake(f"Type the company's name too. News and announcements say that, not {symbol}.")
        return stock


class _Handler(BaseHTTPRequestHandler):
    timeout = 30  # seconds before giving up on a silent connection

    def do_GET(self):
        self._send(*self.server.site.respond("GET", self.path, self.headers))

    def do_POST(self):
        left = int(self.headers.get("Content-Length") or 0)
        if left <= MAX_UPLOAD:
            self._send(*self.server.site.respond("POST", self.path, self.headers, self.rfile.read(left)))
            return
        while left > 0 and (chunk := self.rfile.read(min(left, 65536))):  # browsers send everything before they listen
            left -= len(chunk)
        limit = f"Upload up to {MAX_UPLOAD // 1_000_000} MB at a time."
        self._send(*_page(413, pages.message("That's too big", limit)))

    def _send(self, status, headers, content):
        self.send_response(status)
        for name, value in (headers | {"Content-Length": str(len(content))}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(content)

    def log_message(self, *_):
        pass


class _Server(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"  # on Windows it would let a second copy start on the same port

    def handle_error(self, *args):
        if not isinstance(sys.exception(), ConnectionError):  # browsers often drop a connection they don't need
            super().handle_error(*args)


def main():
    parser = argparse.ArgumentParser(prog="analyser.web", description=__doc__)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA, help="data folder")
    parser.add_argument("--host", default="127.0.0.1", help="address to listen on (default: only this computer)")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    args.data.mkdir(parents=True, exist_ok=True)

    check = DailyCheck(args.data)
    try:
        server = _Server((args.host, args.port), _Handler)
    except OSError as error:
        sys.exit(f"Can't use port {args.port} ({error}). If this page is already running, use that one. "
                 "Otherwise choose another with --port.")
    server.site = Site(args.data, check)
    check.start()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # how a container is asked to stop
    print(f"Open http://localhost:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
