import contextlib
import html
import io
import json
import os
import smtplib
import unittest
import zipfile
from dataclasses import replace
from datetime import date, datetime, timedelta
from unittest.mock import patch

from analyser import companies, daily, forum, holdings, mail, news, report, web

from .test_analyser import (
    EXPORT, TODAY, NseFilesTest, fund_reply, make_bank, make_company, stock_reply, write_export, write_workbook)


class Clock(date):
    @classmethod
    def today(cls):
        return TODAY


class MailServer:
    """Stands in for smtplib.SMTP and SMTP_SSL, and keeps what's sent."""

    def __init__(self):
        self.sent, self.encrypted, self.down = [], False, False

    def connect(self, server, port, timeout, context=None):
        if self.down:
            raise TimeoutError("timed out")
        self.encrypted = context is not None
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def starttls(self, context):
        self.encrypted = True

    def login(self, address, password):
        if not self.encrypted or password != "abcdefghijklmnop":
            raise smtplib.SMTPAuthenticationError(535, b"Username and Password not accepted")

    def send_message(self, message):
        self.sent.append((message["To"], message["Subject"], message.get_content()))


def form(fields, files):
    """The body a browser sends for a form."""
    parts = [f'name="{name}"\r\n\r\n{text}'.encode() for name, text in fields.items()]
    parts += [f'name="files"; filename="{name}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode() + content
              for name, content in files.items()]
    return b"".join(b"--xyz\r\nContent-Disposition: form-data; " + part + b"\r\n" for part in parts) + b"--xyz--\r\n"


class WebTest(NseFilesTest):
    """Sends requests straight to web.Site, without a server or a network."""

    def setUp(self):
        super().setUp()
        listed = self.folder / "companies.csv"
        listed.write_text(f"# Made on {TODAY}\nsymbol,name,former,isin,sector,financial\n"
                          "HDFCBANK,HDFC Bank Limited,,INE040A01034,Banks,yes\n"
                          "HDFCLIFE,HDFC Life Insurance Company Limited,,INE795G01014,Financials,yes\n"
                          "ETERNAL,Eternal Limited,Zomato Limited,INE758T01015,,\n")
        offline = [patch.object(module, "_fetch", side_effect=OSError("offline"))
                   for module in (news, forum, companies)]
        for patcher in (*offline, patch.object(companies, "SHIPPED", listed),
                        patch.object(web, "date", Clock), patch.object(daily, "date", Clock)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.data = self.folder / "data"
        self.data.mkdir()
        self.check = daily.DailyCheck(self.data)
        self.site = web.Site(self.data, self.check)

    def request(self, method, target, fields=None, files=None, headers=None):
        """(status, the page's HTML or the address it goes to)"""
        headers = {"Host": "localhost:8000", "Content-Type": "multipart/form-data; boundary=xyz"} | (headers or {})
        status, sent, content = self.site.respond(method, target, headers, form(fields or {}, files or {}))
        return status, sent.get("Location") or content.decode()

    def add(self, symbol, name):
        """By hand, because it isn't a real company."""
        return self.request("POST", "/add", {"symbol": symbol, "name": name})

    def run_check(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.check.check()

    def page(self, target):
        """Its text, as you'd read it."""
        status, page = self.request("GET", target)
        self.assertEqual(status, 200)
        return html.unescape(page)

    def test_every_stock_gets_what_can_be_checked(self):
        """One has an export, one has a bad export and one has only filings."""
        path = self.folder / "Demo.xlsx"
        write_export(path, EXPORT)
        with zipfile.ZipFile(path, "a") as workbook:
            workbook.comment = b"line\nline\r\nline\r\xff\n"  # bytes that a form reader could change
        export = path.read_bytes()
        self.save_filings(("Resignation", "Resignation of Mr B as Chairman of the company"))
        filings = (self.folder / "filings.csv").read_bytes()
        for symbol, address, files in (
                ("good&co", "/stock/GOOD%26CO", {"Demo.xlsx": export}), ("BAD", "/stock/BAD", {"Demo.xlsx": export}),
                ("DEMO", "/stock/DEMO", {"CF-AN-equities.csv": filings})):
            self.assertEqual(self.add(symbol, "Demo & Co"), (303, f"{address}?checking"))
            self.assertEqual(self.request("POST", f"{address}/files", files=files), (303, f"{address}?checking"))
        self.assertEqual((self.data / "screener" / "GOOD&CO.xlsx").read_bytes(), export)

        def parse(path):
            if path.stem == "BAD":
                raise KeyError("Sales")
            return make_company()

        with patch.object(report, "parse_export", parse):
            self.run_check()
        for text in ("Based on Demo Ltd, results to 30 Sep 2026.", "<title>Latest: \u20b920.00 crore</title>"):
            self.assertIn(text, self.page("/stock/GOOD%26CO"))
        self.assertIn("Couldn't read BAD.xlsx ('Sales' is missing)", self.page("/stock/BAD"))
        for text in ("There's no Screener export for it yet", "Resignation of Mr B as Chairman"):
            self.assertIn(text, self.page("/stock/DEMO"))
        home = self.page("/")
        self.assertIn("Couldn't read BAD.xlsx ('Sales' is missing), so its fundamentals aren't rated.", home)
        self.assertEqual(home.count("Not rated"), 2)

    def test_says_what_an_unrated_stock_needs(self):
        """A bank needs two things, and its page asks for both at once. An insurer's figures look like any company's."""
        for symbol in ("HDFCBANK", "HDFCLIFE"):
            self.add(symbol, "")
        self.run_check()
        for symbol in ("HDFCBANK", "HDFCLIFE"):
            self.assertIn(f'<a href="/stock/{symbol}">Add its Screener export</a> to rate it.', self.page("/"))
        page, bank_form = self.page("/stock/HDFCBANK"), '<details open=""><summary>Bank figures'
        self.assertLess(page.index("Add its Screener export"), page.index(bank_form))
        self.assertLess(page.index(bank_form), page.index("Red flags"))
        self.assertNotIn("Bank figures", self.page("/stock/HDFCLIFE"))

        export = io.BytesIO()
        write_export(export, EXPORT)
        for symbol in ("HDFCBANK", "HDFCLIFE"):
            self.request("POST", f"/stock/{symbol}/files", files={"Demo.xlsx": export.getvalue()})
        with patch.object(report, "parse_export", side_effect=lambda path: (
                make_bank(Interest=[100] * 6) if path.stem == "HDFCBANK" else make_company())):
            self.run_check()
            home = self.page("/")
            self.assertIn('<a href="/stock/HDFCBANK">Add its bank figures</a> to rate it.', home)
            self.assertEqual(home.count("Other financial companies need their own rules"), 1)  # HDFC Life isn't a bank
            self.request("POST", "/stock/HDFCBANK/bank",
                         {"quarter": "Q2FY27", "gross_npa": "1.2", "net_npa": "0.4", "capital_ratio": "17"})
            self.run_check()
        self.assertIn('<span class="badge good">Strong</span>', self.page("/"))

    def test_text_from_outside_cannot_add_markup(self):
        self.add("DEMO", "<script>alert(1)</script>")
        self.run_check()
        pages = [self.request("GET", target)[1] for target in ("/", "/stock/DEMO", "/add?company=%3Cscript%3E")]
        pages.append(self.add("<script>", "")[1])
        for page in pages:
            self.assertNotIn("<script", page)
            self.assertIn("&lt;script&gt;", page)

    def test_shows_what_investors_say_and_takes_another_thread(self):
        self.add("DEMO", "Demo & Co")
        self.run_check()
        self.assertIn("hasn't been read yet", self.page("/stock/DEMO"))
        saved = forum.Thread("Demo & Co", number="7", title="Demo <b>& Co</b>", activity="1 post this month.",
                             posts=[["2026-12-20", "a<i>", 1, "I'm <script>holding</script>", f"{forum.SITE}/t/7/3"]])
        (self.data / "forum" / "threads").mkdir(parents=True)
        (self.data / "forum" / "threads" / "DEMO.json").write_text(json.dumps(vars(saved)))
        page = self.request("GET", "/stock/DEMO")[1]
        for text in ("Demo &lt;b&gt;&amp; Co&lt;/b&gt;", "20 Dec 2026, a&lt;i&gt;", "(1 like): I&#x27;m &lt;script&gt;",
                     f'href="{forum.SITE}/t/7/3"', "never change the call", "Wrong thread?"):
            self.assertIn(text, page)

        status, page = self.request("POST", "/stock/DEMO/thread", {"address": "my <thread>"})
        self.assertEqual(status, 400)
        self.assertIn("That isn't the address of a ValuePickr thread", html.unescape(page))
        self.assertIn('value="my &lt;thread&gt;"', page)
        answer = self.request("POST", "/stock/DEMO/thread", {"address": f"{forum.SITE}/t/demo/12"})
        self.assertEqual(answer, (303, "/stock/DEMO?checking"))
        self.assertEqual(json.loads((self.data / "forum" / "chosen.json").read_text()), {"DEMO": "12"})

    def test_other_websites_cannot_use_it(self):
        here, there = "http://localhost:8000", "https://example.com"
        for method, host, origin, expected in (
                ("GET", "localhost:8000", None, 200), ("GET", "192.168.1.20:8000", None, 200),
                ("GET", "[::1]:8000", None, 200), ("GET", "my-pc.local", None, 200),
                ("GET", "example.com", None, 403),  # a website's name can be made to point to this computer
                ("GET", "", None, 403),
                ("POST", "localhost:8000", here, 303), ("POST", "localhost:8000", there, 403),
                ("POST", "localhost:8000", "http://localhost:3000", 403), ("POST", "localhost:8000", "null", 403)):
            with self.subTest(method=method, host=host, origin=origin):
                target, headers = "/" if method == "GET" else "/check", {"Host": host}
                if origin:
                    headers["Origin"] = origin
                self.assertEqual(self.request(method, target, headers=headers)[0], expected)

    def test_asks_which_company_you_mean(self):
        status, target = self.request("POST", "/add", {"company": "HDFC"})
        self.assertEqual((status, target), (303, "/add?company=HDFC"))
        page = self.page(target)
        for text in ("Which company is it?", 'value="HDFC Bank Limited (HDFCBANK)">HDFC Bank Limited',
                     'value="HDFC Life Insurance Company Limited (HDFCLIFE)">HDFC Life Insurance Company Limited'):
            self.assertIn(text, page)
        self.assertEqual(list(self.data.iterdir()), [])
        for typed, address in (("HDFC Bank Limited (HDFCBANK)", "/stock/HDFCBANK"), ("zomato", "/stock/ETERNAL")):
            self.assertEqual(self.request("POST", "/add", {"company": typed}), (303, f"{address}?checking"))
        self.assertEqual([stock.name for stock in report.read_stocks(self.data)],
                         ["Eternal Limited", "HDFC Bank Limited"])

    def test_a_company_it_does_not_know_can_be_added_by_hand(self):
        target = self.request("POST", "/add", {"company": "New Co"})[1]
        for text in ("No company found", '<details open="">'):
            self.assertIn(text, self.page(target))
        for symbol, name, status, expected in (
                ("new co", "New Co", 400, "isn't an NSE symbol"), ("NEWCO", "", 400, "Type the company's name too"),
                ("newco", "New Co", 303, "/stock/NEWCO?checking"),
                ("hdfcbank", "HDFC", 303, "/stock/HDFCBANK?checking")):
            with self.subTest(symbol=symbol, name=name):
                answer = self.request("POST", target, {"symbol": symbol, "name": name})
                self.assertEqual(answer[0], status)
                self.assertIn(expected, html.unescape(answer[1]))
        self.assertEqual([stock.name for stock in report.read_stocks(self.data)], ["HDFC Bank Limited", "New Co"])

    def test_large_companies_can_be_picked_from_a_list(self):
        self.add("HDFCLIFE", "")
        status, page = self.request("POST", "/find")
        self.assertEqual(status, 400)
        for text in ("Tick the companies you want to follow first.", "Sales+growth+5Years+%3E+12+AND",
                     '<legend>Banks</legend><div class="ticks"><label><input type="checkbox" name="HDFCBANK">'):
            self.assertIn(text, page)
        self.assertNotIn("Eternal", page)
        self.assertEqual(self.request("POST", "/find", {"HDFCBANK": "on", "ETERNAL": "on"}), (303, "/?checking"))
        self.assertEqual([stock.name for stock in report.read_stocks(self.data)],
                         ["HDFC Bank Limited", "HDFC Life Insurance Company Limited"])
        self.assertIn('name="HDFCBANK" checked="" disabled="">', self.page("/find"))

    def test_the_full_name_replaces_a_short_one(self):
        """News about a company is found by its name, so "HDFC" isn't good enough."""
        report.add_stock(self.data, "HDFCBANK", "HDFC")
        self.run_check()
        self.assertIn("<h1>HDFC Bank Limited</h1>", self.page("/stock/HDFCBANK"))

    def test_several_exports_find_their_own_stocks(self):
        """New ones are added. One you added by hand isn't in the list of companies, but still gets its figures."""
        def export(name):
            workbook = io.BytesIO()
            write_export(workbook, EXPORT | {1: ["COMPANY NAME", name]})
            return workbook.getvalue()

        self.add("NEWCO", "New & Co Limited")
        good = {"1.xlsx": export("HDFC BANK LTD"), "2.xlsx": export("NEW & CO LTD")}
        for name, expected in (
                ("ISF LTD", "It isn't clear which NSE stock 3.xlsx is for. The company in it is ISF LTD."),
                ("Hdfc Bank Ltd.", "1.xlsx and 3.xlsx are both for Hdfc Bank Ltd.")):
            with self.subTest(name):
                status, page = self.request("POST", "/upload", files=good | {"3.xlsx": export(name)})
                self.assertEqual(status, 400)
                self.assertIn(expected, html.unescape(page))
                self.assertFalse((self.data / "screener").exists())
        self.assertEqual(self.request("POST", "/upload", files=good), (303, "/?checking"))
        saved = [(stock.symbol, stock.name, stock.export.read_bytes()) for stock in report.read_stocks(self.data)]
        self.assertEqual(saved, [("HDFCBANK", "HDFC Bank Limited", good["1.xlsx"]),
                                 ("NEWCO", "New & Co Limited", good["2.xlsx"])])

    def test_a_brokers_file_adds_the_stocks_you_own(self):
        """A split gives a share a new ISIN, and a bond's is like the one of its company's shares."""
        workbook = io.BytesIO()
        write_workbook(workbook, {"Holdings": {
            12: ["Stock Name", "ISIN", "Quantity", "Average buy price", "Buy value", "Closing price"],
            13: ["ZOMATO LTD", "INE758T01015", 1000, 300, 300000, 270],
            14: ["GOLD FUND", "INF204KB17I5", 10, 50, 500, 60],
            15: ["HDFC BANK LTD", "INE040A01026", 400, 1500, 600000, 1650],
            16: ["HDFC BANK 8% 2030", "INE040A08377", 1, 1000, 1000, 1010]}})
        self.add("DEMO", "Demo & Co")
        files = {"groww.xlsx": workbook.getvalue()}
        status, page = self.request("POST", "/upload", files=files | {"groww (1).xlsx": workbook.getvalue()})
        self.assertEqual(status, 400)
        self.assertIn("groww.xlsx and groww (1).xlsx are both from Groww.", page)
        self.assertEqual(self.request("POST", "/upload", files=files), (303, "/?checking"))
        owned, watched = self.page("/").split("Stocks you're watching")
        self.assertLess(owned.index("HDFC Bank Limited"), owned.index("Eternal Limited"))
        self.assertIn("Demo & Co", watched)
        for text in ("They're worth \u20b99,30,000 in all, which is \u20b930,000 (3%) more than you paid.",
                     "400 shares at \u20b91,650.00 in your broker's file", "Up \u20b960,000 (10%)", "71%",
                     "Down \u20b930,000 (10%)", "29%", "GOLD FUND, HDFC BANK 8% 2030."):
            self.assertIn(text, owned)

    def test_your_shares_decide_which_call_you_see(self):
        self.add("DEMO", "Demo & Co")
        folder = self.data / "results" / "DEMO"
        folder.mkdir(parents=True)
        result = report.Report(
            "DEMO", "Demo & Co", "2026-12-22", 110, "2026-12-22", business="Strong", own="Hold", watch="Wait")
        (folder / "2026-12-22.json").write_text(json.dumps(vars(result)))
        both, own, watch = "<dt>If you own it</dt>", "<dt>You own it</dt>", "<dt>If you're watching</dt>"
        self.assertIn(both, self.page("/stock/DEMO"))
        for shares, average, expected in (("", "100", "the number of shares has to be more than 0"),
                                          ("-2", "", "the number of shares has to be more than 0"),
                                          ("10", "lots", "the average price has to be more than 0")):
            with self.subTest(shares=shares, average=average):
                status, page = self.request("POST", "/stock/DEMO/holding", {"shares": shares, "average": average})
                self.assertEqual(status, 400)
                self.assertIn(expected, page)
                self.assertIn(f'value="{average}"', page)

        answer = self.request("POST", "/stock/DEMO/holding", {"shares": "10", "average": "100"})
        self.assertEqual(answer, (303, "/stock/DEMO"))
        page = self.page("/stock/DEMO")
        for text in (own, "You own 10 shares, bought at \u20b9100.00 on average. At \u20b9110.00 on 22 Dec, that's "
                          "worth \u20b91,100, which is \u20b9100 (10%) more than you paid."):
            self.assertIn(text, page)
        self.assertNotIn(watch, page)
        (folder / "2026-12-23.json").write_text(json.dumps(vars(replace(result, day="2026-12-23", close=55))))
        for target in ("/", "/stock/DEMO"):
            self.assertIn("The price was \u20b9110.00 when you typed them and is \u20b955.00 now, so enter your shares "
                          "again in case there was a bonus or a split.", self.page(target))
        self.request("POST", "/stock/DEMO/remove")
        self.assertEqual(holdings.owned(holdings.read(self.data)), {})

    def save_result(self, symbol, **values):
        folder = self.data / "results" / symbol
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{values['day']}.json").write_text(json.dumps(vars(report.Report(symbol, symbol.title(), **values))))

    def test_charts_show_losses_and_leave_gaps(self):
        self.save_result("DEMO", day="2026-12-22", close=95, close_day="2026-12-22", closes=[80, 100, 90],
                         years=["Mar 2024", "Mar 2025", "Mar 2026", "Latest"],
                         charts=[["Profit", "crore", [None, -50, None, 150]]])
        page = self.page("/stock/DEMO")
        for text in ('<rect x="1" y="75.0" width="8" height="25.0" class="loss">'
                     '<title>Mar 2025: -\u20b950.00 crore</title></rect>',
                     '<rect x="21" y="0.0" width="8" height="75.0"><title>Latest: \u20b9150 crore</title></rect>',
                     '<tr><th>Mar 2026</th><td>\u2013</td></tr>',
                     '10% below its highest', '<polyline points="0,100.0 1,0.0 2,50.0">'):
            self.assertIn(text, page)

    def test_the_track_record_says_whether_the_calls_helped(self):
        self.assertIn("There's nothing to show yet.", self.page("/record"))
        (self.data / "prices").mkdir()
        (self.data / "prices" / "147625.json").write_text(fund_reply(100, 105))
        for symbol, call, price in (
                ("UP", "Buy", 110), ("SLOW", "Buy", 104), ("DOWN", "Avoid", 97), ("FLY", "Avoid", 119)):
            (self.data / "prices" / f"{symbol}.csv").write_text(stock_reply(100, price))
            self.save_result(symbol, day="2026-12-15", watch=call)
        page = self.page("/record")
        for text in ("covers only 1 week.", '<span class="badge good">5 points better</span>',
                     '<span class="badge bad">1 point worse</span>', '<span class="badge good">8 points worse</span>',
                     "1 of 2 did better than the fund. On average they changed by +7%, and the fund by +5%.",
                     "1 of 2 did worse than the fund. On average they changed by +8%, and the fund by +5%."):
            self.assertIn(text, page)

    def set_time(self, text):
        now = type("Now", (datetime,), {"now": classmethod(lambda cls: datetime.fromisoformat(text))})
        for module in (web, daily):
            patcher = patch.object(module, "datetime", now)
            patcher.start()
            self.addCleanup(patcher.stop)

    def mail_server(self):
        server = MailServer()
        patcher = patch.multiple(smtplib, SMTP=server.connect, SMTP_SSL=server.connect)
        patcher.start()
        self.addCleanup(patcher.stop)
        return server

    def test_an_email_account_is_saved_only_if_it_works(self):
        server, account = self.mail_server(), {"address": "me@example.com", "password": "my normal password"}
        for wrong, problem in (({}, "smtp.gmail.com didn't accept this address and password. Gmail only takes an app"),
                               ({"to": "me@example"}, "\u201cme@example\u201d isn't an email address"),
                               ({"server": "https://mail.example.com"}, "isn't the name of a mail server"),
                               ({"port": "99999"}, "\u201c99999\u201d isn't a port")):
            status, page = self.request("POST", "/settings/email", account | wrong)
            self.assertEqual(status, 400)
            self.assertIn(problem, html.unescape(page))
            self.assertIn('value="me@example.com"', page)
            self.assertNotIn(account["password"], page)
        self.assertEqual((list(self.data.iterdir()), server.sent), ([], []))

        for port in ("465", "587"):  # encrypted from the start, and after the greeting
            account = {"address": "me@example.com", "password": "abcd efgh ijkl mnop", "to": "you@example.com",
                       "port": port}
            self.assertEqual(self.request("POST", "/settings/email", account), (303, "/settings?sent"))
            self.assertEqual(server.sent.pop()[0], "you@example.com")
        page = self.page("/settings?sent")
        self.assertIn("Sent to you@example.com.", page)
        self.assertNotIn("abcd", page)
        if os.name == "posix":
            self.assertEqual((self.data / "email.json").stat().st_mode & 0o777, 0o600)

        self.request("POST", "/settings/stop")
        self.assertEqual(list(self.data.iterdir()), [])

    def test_the_email_goes_out_once_each_morning(self):
        """If it can't be sent, the next check tries again."""
        self.set_time("2026-12-22T20:00")
        server = self.mail_server()
        self.add("DEMO", "Demo Limited")
        self.request("POST", "/settings/email", {"address": "me@example.com", "password": "abcdefghijklmnop"})
        for time, down, sent in (("2026-12-22T21:00", False, 1), ("2026-12-23T07:59", False, 1),
                                 ("2026-12-23T08:01", True, 1), ("2026-12-23T09:01", False, 2),
                                 ("2026-12-23T10:00", False, 2), ("2026-12-24T08:01", False, 3)):
            with self.subTest(time):
                self.set_time(time)
                server.down = down
                self.run_check()
                self.assertEqual(len(server.sent), sent)
                problem = "Couldn't send the morning email: smtp.gmail.com can't be reached on port 465 (timed out)."
                self.assertEqual(problem in self.page("/"), down)

    def test_the_email_says_whats_new_since_the_last_one(self):
        """Including what a check found later that same day, which replaced the result the last email was based on."""
        server = self.mail_server()
        for symbol in ("GOOD", "OTHER"):
            self.add(symbol, symbol)
        self.request("POST", "/stock/GOOD/holding", {"shares": "10", "average": "80"})
        buy = {"business": "Strong", "price": "Fair", "own": "Hold, OK to add", "watch": "Buy", "close": 100,
               "close_day": "2026-12-21"}
        self.save_result("GOOD", day="2026-12-22", **buy)
        self.save_result("OTHER", day="2026-12-22", business="Not rated", own="Not rated", watch="Not rated")
        self.add("LOW", "Low")
        self.save_result("LOW", day="2026-12-22", business="Strong", price="Fair", own="Hold, don't add",
                         watch="Wait", held_back="Lowered", unchecked=["Filings"])
        self.set_time("2026-12-22T08:01")
        self.request("POST", "/settings/email", {"address": "me@example.com", "password": "abcdefghijklmnop"})

        for day in ("2026-12-22", "2026-12-23"):
            self.save_result("GOOD", day=day, **buy | {"own": "Hold, don't add"}, flags=[["Fraud", ""]])
        mail.send_update(self.data, datetime(2026, 12, 23, 8, 1), datetime(2026, 12, 23, 8), ["RBI is down."])
        mail.send_update(self.data, datetime(2026, 12, 24, 8, 1), datetime(2026, 12, 24, 8), [])
        first, second, third = server.sent
        self.assertEqual([subject for _, subject, _ in server.sent], [
            "Your stocks on 22 Dec", "Your stocks on 23 Dec: 2 changes", "Your stocks on 24 Dec: nothing new"])
        for text in ("Good: Hold, OK to add\n", "worth \u20b91,000, which is \u20b9200 (25%) more than you paid",
                     "STOCKS YOU'RE WATCHING\n\nLow: Wait\nBusiness: Strong. Price: Fair. Red flags: none so far.",
                     "Other: Not rated\nAdd its Screener export to rate it.\nRed flags: none.\n",
                     "some checks aren't complete. Until they are, \u201cBuy\u201d becomes \u201cWait\u201d"):
            self.assertIn(text, first[2])
        self.assertIn("WHAT'S NEW\n- Good: \u201cHold, OK to add\u201d is now \u201cHold, don't add\u201d\n"
                      "- Good: new red flag, Fraud\n\nSTOCKS YOU OWN\n", second[2])
        self.assertIn("COULDN'T BE CHECKED\n- RBI is down.\n", second[2])
        self.assertNotIn("WHAT'S NEW", third[2])

    def test_nothing_is_saved_if_one_file_is_wrong(self):
        good = {"ind_nifty500list (1).csv": b"Company Name,Industry,Symbol\nDemo & Co Ltd.,Power,DEMO\n"}
        wrong = "\u0915\u0902\u092a\u0928\u0940.csv"  # a Hindi name
        status, page = self.request("POST", "/settings/files", files=good | {wrong: b"Date,Close\n1 Jan,100\n"})
        self.assertEqual(status, 400)
        self.assertIn(f"{wrong} isn't a file this can use", html.unescape(page))
        self.assertEqual(list(self.data.iterdir()), [])
        self.assertEqual(self.request("POST", "/settings/files", files=good), (303, "/settings?saved"))
        self.assertTrue((self.data / "nse" / "ind_nifty500list.csv").exists())

    def test_shows_what_changed_and_keeps_past_results(self):
        self.add("DEMO", "Demo & Co")
        buy = report.Report("DEMO", "Demo & Co", "2026-12-22", own="Hold", watch="Buy")
        wait = report.Report("DEMO", "Demo & Co", "2026-12-23", own="Sell", watch="Wait", flags=[["Fraud", ""]])
        folder = self.data / "results" / "DEMO"
        folder.mkdir(parents=True)
        for result in (buy, wait):
            (folder / f"{result.day}.json").write_text(json.dumps(vars(result)))
        for owned, expected in (
                (None, ["if you own it, \u201cHold\u201d is now \u201cSell\u201d",
                        "if you're watching, \u201cBuy\u201d is now \u201cWait\u201d"]),
                ("OTHER", ["\u201cBuy\u201d is now \u201cWait\u201d"]),
                ("DEMO", ["\u201cHold\u201d is now \u201cSell\u201d"])):
            with self.subTest(owned=owned):
                if owned:
                    holdings.save_typed(self.data, owned, "1", "", TODAY)
                self.assertEqual([text for _, text in report.changes(self.data, TODAY)],
                                 [*expected, "new red flag, Fraud"])
        self.assertEqual(report.changes(self.data, TODAY + timedelta(days=1)), [])
        self.assertIn("This is a past result.", self.page("/stock/DEMO?day=2026-12-22"))
        self.assertEqual(self.request("GET", "/stock/DEMO?day=../../last_check")[0], 404)

        self.assertEqual(self.request("POST", "/stock/DEMO/remove"), (303, "/"))
        self.assertIn("No longer tracked", self.page("/"))
        self.assertIn("22 Dec 2026", self.page("/stock/DEMO"))


class DailyCheckTest(unittest.TestCase):
    def test_when_a_check_is_due(self):
        for name, finished, failed, tries, now, expected in (
                ("before 8", "2026-12-22T08:01", False, 1, "2026-12-23T07:59", False),
                ("at 8", "2026-12-22T08:01", False, 1, "2026-12-23T08:00", True),
                ("done today", "2026-12-23T08:01", False, 1, "2026-12-23T20:00", False),
                ("done today, but before 8", "2026-12-23T01:00", False, 1, "2026-12-23T08:00", True),
                ("switched on again in the evening", "2026-12-19T08:01", False, 1, "2026-12-23T19:00", True),
                ("a download just failed", "2026-12-23T08:01", True, 1, "2026-12-23T08:59", False),
                ("a download failed an hour ago", "2026-12-23T08:01", True, 1, "2026-12-23T09:01", True),
                ("downloads keep failing", "2026-12-23T11:01", True, 4, "2026-12-23T13:00", False)):
            with self.subTest(name):
                last = {"finished": finished, "failed": ["RBI"] if failed else [], "tries": tries}
                self.assertEqual(daily.is_due(last, datetime.fromisoformat(now)), expected)
