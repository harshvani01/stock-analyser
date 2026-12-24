import contextlib
import csv
import html
import io
import json
import unittest
import zipfile
from datetime import date, datetime, timedelta
from unittest.mock import patch

from analyser import daily, forum, news, report, web

from .test_analyser import EXPORT, TODAY, NseFilesTest, make_company, write_export


class Clock(date):
    @classmethod
    def today(cls):
        return TODAY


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
        for patcher in (patch.object(news, "_fetch", side_effect=OSError("offline")),
                        patch.object(forum, "_fetch", side_effect=OSError("offline")),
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

    def add(self, stock, name="", **files):
        return self.request("POST", "/add", {"stock": stock, "name": name}, files)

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
        fields = {"stock": "good&co", "name": ""}
        added = self.request("POST", "/add", fields, {"Demo.xlsx": export})
        self.assertEqual(added, (303, "/stock/GOOD%26CO?checking"))
        self.assertEqual((self.data / "screener" / "GOOD&CO.xlsx").read_bytes(), export)
        self.request("POST", "/add", {"stock": "BAD"}, {"Demo.xlsx": export})
        self.request("POST", "/add", {"stock": "DEMO", "name": "Demo & Co"}, {"CF-AN-equities.csv": filings})

        def parse(path):
            if path.stem == "BAD":
                raise KeyError("Sales")
            return make_company()

        with patch.object(report, "parse_export", parse):
            self.run_check()
        self.assertIn("Based on Demo Ltd, results to 30 Sep 2026.", self.page("/stock/GOOD%26CO"))
        self.assertIn("Couldn't read BAD.xlsx ('Sales' is missing)", self.page("/stock/BAD"))
        for text in ("There's no Screener export for it yet", "Resignation of Mr B as Chairman"):
            self.assertIn(text, self.page("/stock/DEMO"))

    def test_text_from_outside_cannot_add_markup(self):
        self.add("DEMO", "<script>alert(1)</script>")
        self.run_check()
        pages = [self.request("GET", target)[1] for target in ("/", "/stock/DEMO")]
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

    def test_finds_a_stock_by_symbol_or_part_of_its_name(self):
        with io.StringIO() as text:
            csv.writer(text).writerows([
                ("Company Name", "Industry", "Symbol", "Series", "ISIN Code"),
                ("HDFC Bank Ltd.", "Financial Services", "HDFCBANK", "EQ", "INE040A01034"),
                ("HDFC Life Insurance Company Ltd.", "Financial Services", "HDFCLIFE", "EQ", "INE795G01014"),
                ("Infosys Ltd.", "Information Technology", "INFY", "EQ", "INE009A01021")])
            listed = text.getvalue().encode()
        target, files = "/settings/files", {"ind_nifty500list (1).csv": listed}
        self.assertEqual(self.request("POST", target, files=files), (303, "/settings?saved"))
        for stock, name, status, expected in (
                ("infy", "", 303, "/stock/INFY?"), ("Infosys", "", 303, "/stock/INFY?"),
                ("hdfc", "", 400, "HDFCBANK (HDFC Bank Ltd.), HDFCLIFE (HDFC Life Insurance Company Ltd.)"),
                ("new co", "", 400, "isn't an NSE symbol"), ("NEWCO", "", 400, "Type the company's name too"),
                ("NEWCO", "New Co", 303, "/stock/NEWCO?")):
            with self.subTest(stock=stock, name=name):
                answer = self.add(stock, name)
                self.assertEqual(answer[0], status)
                self.assertIn(expected, html.unescape(answer[1]))

    def test_nothing_is_saved_if_one_file_is_wrong(self):
        self.save_filings()
        self.save_pledges()
        good = (self.folder / "pledged.csv").read_bytes()
        fields, wrong = {"stock": "DEMO", "name": "Demo & Co"}, "\u0915\u0902\u092a\u0928\u0940.csv"  # a Hindi name
        status, page = self.request("POST", "/add", fields, {"pledged.csv": good, wrong: b"Date,Close\n1 Jan,100\n"})
        self.assertEqual(status, 400)
        self.assertIn(f"{wrong} isn't one of the NSE files", html.unescape(page))
        self.assertIn('value="Demo &amp; Co"', page)  # what you typed is still there
        self.assertEqual(list(self.data.iterdir()), [])

    def test_shows_what_changed_and_keeps_past_results(self):
        self.add("DEMO", "Demo & Co")
        buy = report.Report("DEMO", "Demo & Co", "2026-12-22", own="Hold", watch="Buy")
        wait = report.Report("DEMO", "Demo & Co", "2026-12-23", own="Hold", watch="Wait", flags=[["Fraud", ""]])
        folder = self.data / "results" / "DEMO"
        folder.mkdir(parents=True)
        for result in (buy, wait):
            (folder / f"{result.day}.json").write_text(json.dumps(vars(result)))
        self.assertEqual([text for _, text in report.changes(self.data, TODAY)],
                         ["if you are watching, \u201cBuy\u201d is now \u201cWait\u201d", "new red flag, Fraud"])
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
