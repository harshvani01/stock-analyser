import contextlib
import csv
import io
import json
import os
import shutil
import tempfile
import unittest
import zipfile
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from analyser import __main__ as command
from analyser import charts, companies, dips, forum, holdings, names, news, prices, record, redflags, report
from analyser.banks import BankFigures, read_banks
from analyser.market import index_ratios, sector_ratio
from analyser.scorecard import Result, hold_back, latest_due_quarter, rate
from analyser.screener import Company, parse_export

TODAY = date(2026, 12, 23)


def make_company(**changes):
    """A strong business at P/E 15, against its own usual P/E of 20."""
    profit = [10, 11.5, 13.2, 15.2, 17.5, 20.1]
    annual = {
        "Sales": [100, 115, 132, 152, 175, 201],
        "Net profit": profit,
        "Profit before tax": [p * 1.3 for p in profit],
        "Interest": [0] * 6,
        "Equity Share Capital": [10] * 6,
        "Reserves": [40] * 6,
        "Borrowings": [0] * 6,
        "Cash from Operating Activity": profit,
    }
    annual.update(changes.pop("annual", {}))
    fields = dict(
        name="Demo Ltd",
        market_cap=300,
        years=[date(y, 3, 31) for y in range(2021, 2027)],
        annual=annual,
        prices=[p * 20 for p in profit],
        shares=[1] * 6,
        quarters=[date(2025, 12, 31), date(2026, 3, 31), date(2026, 6, 30), date(2026, 9, 30)],
        quarterly={"Net profit": [5, 5, 5, 5]},
    )
    fields.update(changes)
    return Company(**fields)


def five_quarters(**amounts):
    """Fields for make_company, with each row's amounts in the first quarter and the same one a year later."""
    names = {"sales": "Sales", "interest": "Interest", "other": "Other Income", "before_tax": "Profit before tax",
             "profit": "Net profit"}
    ends = [date(2025, 9, 30), date(2025, 12, 31), date(2026, 3, 31), date(2026, 6, 30), date(2026, 9, 30)]
    return dict(quarters=ends,
                quarterly={names[row]: [before, 60, 60, 60, now] for row, (before, now) in amounts.items()})


def details(result):
    return {area.name: area.detail for area in result.areas}


class ScorecardTest(unittest.TestCase):
    def test_strong_cheap_business_is_a_buy(self):
        result = rate(make_company(), TODAY, "Information Technology", ("Nifty IT", 20))
        self.assertEqual((result.business, result.price), ("Strong", "Cheap"))
        self.assertEqual((result.own, result.watch), ("Hold, OK to add", "Buy"))

    def test_expensive_needs_to_be_above_both_own_history_and_sector(self):
        company = make_company(market_cap=800)  # P/E 40
        self.assertEqual(rate(company, TODAY, "Healthcare", ("Sector", 50)).price, "Fair")
        self.assertEqual(rate(company, TODAY, "Healthcare", ("Sector", 20)).price, "Expensive")

    def test_an_expensive_stock_has_a_price_at_which_it_would_be_fair(self):
        company = make_company(market_cap=600, price=1000)  # P/E 30, usually 20
        for sector, fair_at in ((None, 867), (("Sector", 22), 953), (("Sector", 10), 867)):
            with self.subTest(sector):
                self.assertEqual(round(rate(company, TODAY, sector=sector).fair_at), fair_at)
                above, below = (rate(company, TODAY, sector=sector, close=fair_at + change) for change in (2, -2))
                self.assertEqual((above.price, round(above.fair_at)), ("Expensive", fair_at))
                self.assertEqual((below.price, below.fair_at), ("Fair", None))
        self.assertIsNone(rate(make_company(market_cap=600), TODAY, close=1000).fair_at)  # no price in the export

    def test_two_weak_areas_make_a_weak_business(self):
        company = make_company(annual={"Borrowings": [200] * 6, "Cash from Operating Activity": [1] * 6})
        result = rate(company, TODAY)
        self.assertEqual((result.business, result.own, result.watch), ("Weak", "Consider selling", "Avoid"))

    def test_missing_latest_results_gives_no_call(self):
        company = make_company(quarters=[date(2025, 9, 30), date(2025, 12, 31), date(2026, 3, 31), date(2026, 6, 30)])
        result = rate(company, TODAY)
        self.assertEqual((result.own, result.watch), ("No call", "No call"))
        self.assertNotIn("Next results", details(result))
        # March-quarter results get 60 days, so they aren't due in mid-May.
        self.assertEqual(latest_due_quarter(date(2027, 5, 15)), date(2026, 12, 31))

    def test_half_yearly_results_give_no_call(self):
        half_years = [date(2025, 3, 31), date(2025, 9, 30), date(2026, 3, 31), date(2026, 9, 30)]
        result = rate(make_company(quarters=half_years), TODAY)  # two years of profit, so its P/E would look low
        self.assertEqual((result.price, result.own, result.watch), (None, "No call", "No call"))
        self.assertIn("every six months", result.notes[0])

    def test_too_many_unknown_areas_give_no_call_and_say_so(self):
        result = rate(make_company(annual={"Reserves": [None] * 6}), TODAY)  # returns and debt need them
        self.assertEqual((result.watch, result.notes),
                         ("No call", ["At least two of its four areas can't be rated, so there's no call."]))

    def test_financial_companies_are_not_rated(self):
        self.assertEqual(rate(make_company(), TODAY, "Financial Services").watch, "Not rated")

    def test_latest_price_updates_the_pe(self):
        company = make_company(price=100)  # P/E 15
        self.assertEqual(rate(company, TODAY, close=120).price_detail, "P/E 18.0 vs own 5y median 20.0")
        halved = rate(company, TODAY, close=50)  # a crash or a bonus, so it mustn't look cheap
        self.assertEqual((halved.price, halved.watch), (None, "Wait"))
        self.assertNotIn("Growth needed", details(halved))

    def test_latest_quarter_is_compared_with_the_same_one_a_year_earlier(self):
        cases = {
            "steady growth": (dict(sales=(100, 104), profit=(10, 11)), "earlier: revenue +4%, profit +10%", False),
            "a small fall": (dict(profit=(100, 96)), "profit -4%", False),
            "a bigger fall": (dict(profit=(100, 95)), "profit -5%", True),
            "less other income": (dict(profit=(100, 90), before_tax=(130, 117), other=(30, 15)), "tax +2%", True),
            "a one-off gain": (dict(profit=(100, 105), before_tax=(130, 137), other=(10, 30)), "tax -11%", True),
            "a loss": (dict(profit=(30, -12)), "a loss of ₹12 crore instead of a profit of ₹30 crore", True),
            "a smaller loss": (dict(profit=(-30, -2.5)), "a loss of ₹2.5 crore instead of a loss of ₹30 crore", False),
        }
        for name, (amounts, expected, weaker) in cases.items():
            with self.subTest(name):
                result = rate(make_company(**five_quarters(**amounts)), TODAY)
                self.assertTrue(details(result)["Latest quarter"].endswith(expected))
                self.assertEqual("Without other income" in details(result)["Latest quarter"], "other" in amounts)
                self.assertEqual(result.weaker_quarter, weaker)

        gap = five_quarters(profit=(100, 50))
        gap["quarters"][0] = date(2025, 6, 30)
        self.assertNotIn("Latest quarter", details(rate(make_company(**gap), TODAY)))

    def test_growth_needed_depends_on_the_pe_and_dividends(self):
        half_paid_out = {"Dividend Amount": [5, 5.75, 6.6, 7.6, 8.75, 10.05]}
        cases = [
            (dict(), "about 9% a year for 10 years. Profit per share +15% a year over 5y"),  # P/E 15, usually 20
            (dict(market_cap=800), "about 20% a year"),  # P/E 40
            (dict(market_cap=200, prices=[p * 10 for p in (10, 11.5, 13.2, 15.2, 17.5, 20.1)]), "about 12% a year"),
            (dict(annual=half_paid_out), "about 6% a year"),
            (dict(market_cap=60, annual=half_paid_out), "profit doesn't have to grow"),  # P/E 3
        ]
        for changes, expected in cases:
            with self.subTest(expected):
                self.assertIn(expected, details(rate(make_company(**changes), TODAY))["Growth needed"])


def make_bank(**annual):
    """Profit and shares both double in a merger, so profit per share grows 8% a year, not 24%."""
    figures = {
        "Net profit": [100, 108, 117, 252, 272, 294],
        "Total": [5000, 5400, 5800, 12600, 13600, 14700],
        "Equity Share Capital": [10, 10, 10, 20, 20, 20],
        "Reserves": [490, 540, 590, 1280, 1380, 1480],
    }
    figures.update(annual)
    return make_company(market_cap=3000, annual=figures, prices=[100, 110, 120, 130, 140, 150],
                        shares=[10, 10, 10, 20, 20, 20])


class BankTest(unittest.TestCase):
    FIGURES = BankFigures(date(2026, 9, 30), gross_npa=1.2, net_npa=0.4, capital_ratio=17)

    def test_bank_is_rated_on_bank_measures_and_price_to_book(self):
        result = rate(make_bank(), TODAY, "Financial Services", ("Nifty Bank", 1.5), self.FIGURES)
        self.assertEqual({a.name: a.rating for a in result.areas if a.rating},
                         {"Growth": "OK", "Returns": "Strong", "Bad loans": "Strong", "Capital": "Strong"})
        self.assertEqual((result.business, result.price, result.watch), ("Strong", "Fair", "Buy"))
        self.assertEqual(result.price_detail, "P/B 2.00 vs own 5y median 2.00 vs Nifty Bank 1.50")

    def test_good_past_years_do_not_hide_a_collapse(self):
        company = make_bank(**{"Net profit": [100, 108, 117, 252, 272, 60]})
        result = rate(company, TODAY, bank=self.FIGURES)
        self.assertEqual({a.name: a.rating for a in result.areas}["Returns"], "Weak")
        self.assertEqual(result.business, "Weak")

    def test_bank_quarter_shows_net_interest_income(self):
        company = replace(make_bank(), **five_quarters(sales=(100, 130), interest=(60, 86), profit=(10, 11),
                                                       before_tax=(13, 15), other=(2, 9)))
        result = rate(company, TODAY, bank=self.FIGURES)
        self.assertEqual(details(result)["Latest quarter"], "July to September 2026, compared with a year earlier: "
                                                            "net interest income +10%, profit +10%")
        self.assertEqual(details(result)["Next results"], "October to December 2026, due by 14 Feb 2027. "
                                                          "Get a new Screener export then, and add its new ratios")

    def test_bank_figures_for_the_wrong_quarter_give_no_call(self):
        for quarter_end in (date(2026, 6, 30), date(2027, 9, 30)):  # one quarter behind, and a mistyped year
            with self.subTest(quarter_end):
                result = rate(make_bank(), TODAY, bank=BankFigures(quarter_end, 1.2, 0.4, 17))
                self.assertEqual((result.own, result.watch), ("No call", "No call"))


class ChartsTest(unittest.TestCase):
    def last_two(self, company, close, is_bank=False):
        labels, figures = charts.yearly(company, is_bank, close)
        self.assertEqual(labels[-2:], ["Mar 2026", "Latest"])
        return {title: amounts[-2:] for title, _, amounts in figures}

    def test_last_bar_is_left_out_when_it_would_mislead(self):
        cases = {
            "all known": ({}, 90, [20.1, 20], [402, 90]),
            "a crash or a bonus since the export": ({}, 50, [20.1, 20], [402, None]),
            "half-yearly results": ({"quarters": [date(2025, 3, 31), date(2025, 9, 30), date(2026, 3, 31),
                                                  date(2026, 9, 30)]}, 90, [20.1, None], [402, 90]),
            "quarters older than the last year": ({"quarters": [date(2025, 3, 31), date(2025, 6, 30), date(2025, 9, 30),
                                                                date(2025, 12, 31)]}, 90, [20.1, None], [402, 90]),
        }
        for name, (changes, close, profit, price) in cases.items():
            with self.subTest(name):
                figures = self.last_two(make_company(price=100, **changes), close)
                self.assertEqual(figures, {"Revenue": [201, None], "Profit": profit, "Share price": price})

    def test_a_company_too_new_for_a_full_year_has_none(self):
        new = make_company(years=[], prices=[], shares=[], annual=dict.fromkeys(make_company().annual, []))
        self.assertEqual(charts.yearly(new, is_bank=False), (["Latest"], []))

    def test_a_banks_merger_does_not_look_like_growth(self):
        _, figures = charts.yearly(replace(make_bank(), price=150), is_bank=True)
        self.assertEqual(figures, [["Profit per share", "", [10, 10.8, 11.7, 12.6, 13.6, 14.7, 1]],  # 5 a quarter
                                   ["Book value per share", "", [50, 55, 60, 65, 70, 75, None]],
                                   ["Share price", "", [100, 110, 120, 130, 140, 150, 150]]])


class FolderTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)


class SavedFilesTest(FolderTest):
    def test_banks_file_keeps_the_newest_quarter(self):
        path = self.folder / "banks.csv"
        path.write_text("symbol,quarter,gross_npa,net_npa,capital_ratio\n"
                        "hdfcbank,Q2FY27,1.11%,0.37%,18.9\n"
                        "HDFCBANK,Q4FY26,1.15,0.38,19.7\n")
        self.assertEqual(read_banks(path), {"HDFCBANK": BankFigures(date(2026, 9, 30), 1.11, 0.37, 18.9)})

    def test_mistake_in_banks_file_names_the_line(self):
        path = self.folder / "banks.csv"
        path.write_text("symbol,quarter,gross_npa,net_npa,capital_ratio\nHDFCBANK,Sep 2026,1.11,0.37,18.9\n")
        with self.assertRaisesRegex(ValueError, "banks.csv line 2: quarter should look like Q2FY27"):
            read_banks(path)

    def test_newest_index_file_is_used(self):
        # Sorting by name would pick 31 October; the other is a browser's second download.
        for name, pb in (("ind_close_all_31102026.csv", "9"), ("ind_close_all_01122026 (1).csv", "1.89")):
            (self.folder / name).write_text(f"Index Name,P/E,P/B\nNIFTY BANK,13.87,{pb}\nNifty India VIX,-,-\n")
        day, ratios = index_ratios(self.folder)
        self.assertEqual(day, date(2026, 12, 1))
        self.assertEqual(sector_ratio(ratios, "Financial Services", is_bank=True), ("Nifty Bank", 1.89))


class NseFilesTest(FolderTest):
    """Saves files laid out like NSE's downloads, with made-up rows."""

    def save_filings(self, *filings, months=range(13), day=date(2026, 11, 2), symbol="DEMO"):
        """A routine filing every 30 days up to today, plus (type, text) `filings` by `symbol` on `day`."""
        rows = [("DEMO", TODAY - timedelta(days=30 * month), "Press Release", "a new plant") for month in months]
        rows += [(symbol, day, *filing) for filing in filings]
        self.save("filings.csv", [{
            "SYMBOL": symbol, "COMPANY NAME": "Demo & Co. Limited", "SUBJECT": kind,
            "DETAILS": text if kind == "News Verification" else
            f"Demo & Co. Limited has informed the Exchange regarding {text}.",
            "BROADCAST DATE/TIME": f"{day:%d-%b-%Y} 18:23:52", "ATTACHMENT": f"https://example.com/{number}.pdf",
        } for number, (symbol, day, kind, text) in enumerate(rows)])

    def save_pledges(self, percent="0.00", holding="1000", company="Demo and Co. Limited", day=TODAY):
        self.save("pledged.csv", [{
            "NAME OF COMPANY": company, "TOTAL PROMOTER HOLDING NO. OF SHARES (A)": holding,
            redflags.PLEDGED: percent, "BROADCAST DATE": f"{day:%d-%b-%Y} 16:30:38"}])

    def save(self, name, rows):
        with (self.folder / name).open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, list(rows[0]), quoting=csv.QUOTE_ALL)
            writer.writeheader()
            writer.writerows(rows)


class RedFlagTest(NseFilesTest):
    def check(self, is_bank=False):
        filings, pledges, problems = redflags.read_saved(self.folder)
        self.assertEqual(problems, [])
        return redflags.check("DEMO", "DEMO & CO LTD", filings, pledges, TODAY, is_bank)

    def call(self, check):
        result = rate(make_company(), TODAY, "Information Technology", ("Nifty IT", 20))  # a "Buy"
        hold_back(result, check)
        return result.own, result.watch

    def test_only_serious_filings_are_red_flags(self):
        self.save_pledges()
        news = "The Exchange has sought clarification from Demo & Co. Limited with respect to recent news item captioned "
        default = "Defaults on Payment of Interest/Principal"
        cases = [
            ("flag", default, default),
            ("flag", "Updates", "disclosure of defaults on payment of interest"),
            ("flag", "General Updates", "initiation of forensic audit"),
            ("flag", "Resignation", "Resignation of Ms A as Chief Financial Officer of the company"),
            ("flag", "Updates", "resignation of Ms A, CFO"),
            ("flag", "Resignation", "Resignation of Mr B as Non- Executive Independent Director of the company"),
            ("flag", "News Verification", news + '"Demo shares fall after report of firing three executives".'),
            ("look", default, "Nil default for the quarter"),
            ("look", "Resignation", "Resignation of Mr C w.e.f. November 02, 2026"),
            ("look", "Resignation of Director/KMP/SMP", "Resignation of Director/KMP/SMP"),
            ("look", "Cessation", "Cessation of Mr B as Managing Director of the company"),
            ("look", "General Updates", "an internal review of a business arrangement"),
            ("look", "Credit Rating- Revision", "upgrade of its Issuer Default Rating"),
            (None, "Resignation", "Resignation of Mr B as Non- Executive, Non- Independent Director of the company"),
            (None, "Resignation", "Resignation of Mr D as Company Secretary of the company"),
            (None, "News Verification", news + '"Fire at Demo\'s coal-fired plant halts output".'),
        ]
        for expected, kind, text in cases:
            with self.subTest(kind=kind, text=text):
                self.save_filings((kind, text))
                check = self.check()
                self.assertEqual((len(check.flags), len(check.look)), (expected == "flag", expected == "look"))
                self.assertEqual(check.unchecked, [])
                self.assertEqual(self.call(check)[1], "Wait" if expected == "flag" else "Buy")

    def test_fraud_filing_is_a_red_flag_except_at_a_bank(self):
        self.save_filings(("Frauds initial disclosure", "Frauds initial disclosure"))
        for is_bank, flags in ((False, 1), (True, 0)):
            with self.subTest(is_bank=is_bank):
                check = self.check(is_bank)
                self.assertEqual((len(check.flags), len(check.look)), (flags, 1 - flags))

    def test_repeated_filings_are_listed_once(self):
        self.save_pledges()
        news = ("The Exchange has sought clarification from Demo & Co. Limited with respect to recent news item "
                "captioned SEBI probes Demo. The response from the Company is ")
        question, reply = ("News Verification", news + "awaited."), ("News Verification", news + "attached.")
        orders = ("Action(s) taken or orders passed", "Action(s) taken or orders passed")
        unnamed = ("Resignation of Director/KMP/SMP", "Resignation of Director/KMP/SMP")
        independent = ("Resignation of Independent director", "Resignation of Independent director")
        auditor = ("Resignation of Statutory Auditor", "Resignation of Statutory Auditor")
        chair = ("Resignation", "Resignation of Mr B as Chairman of the company")
        finance_chief = ("Resignation", "Resignation of Ms A as Chief Financial Officer of the company")
        cases = {
            "NSE's question and the company's reply": ((question, reply), (1, 0)),
            "orders, which are only counted": ((orders, orders), (0, 1)),
            "two unnamed resignations": ((unnamed, unnamed), (0, 2)),
            "one resignation, with and without the name": ((chair, independent, unnamed), (1, 0)),
            "different people on the same day": ((finance_chief, independent, auditor), (3, 0)),
        }
        for name, (filings, expected) in cases.items():
            with self.subTest(name):
                self.save_filings(*filings)
                check = self.check()
                self.assertEqual((len(check.flags), len(check.look)), expected)

    def test_filings_from_the_same_second_keep_the_same_order(self):
        self.save_filings(("Resignation", "Resignation of Mr B as Chairman of the company"),
                          ("Resignation", "Resignation of Ms A as Chief Financial Officer of the company"))
        filings = sorted(redflags.read_saved(self.folder)[0], key=repr)
        listed = [redflags.check("DEMO", "DEMO & CO LTD", group, {}, TODAY).flags for group in (filings, filings[::-1])]
        self.assertEqual(len(listed[0]), 2)
        self.assertEqual(*listed)

    def test_only_this_companys_last_year_counts(self):
        for symbol, days_ago, flags in (("DEMO", 365, 1), ("DEMO", 366, 0), ("OTHER", 10, 0)):
            with self.subTest(symbol=symbol, days_ago=days_ago):
                self.save_filings(("Resignation", "Resignation of Mr B as Chairman of the company"),
                                  day=TODAY - timedelta(days=days_ago), symbol=symbol)
                self.assertEqual(len(self.check().flags), flags)

    def test_unfinished_checks_hold_back_a_buy(self):
        cases = {
            "nothing saved": (None, None),
            "only the pledged-data file saved": (None, {}),
            "filings stop two months ago": (range(2, 13), {}),
            "a gap in the middle": ([0, 1, 2, 6, 7, 8, 9, 10, 11, 12], {}),
            "company not in the pledged-data file": (range(13), {"company": "Other Limited"}),
            "no figure in the pledged-data file": (range(13), {"percent": ""}),
            "old pledged-data file": (range(13), {"day": date(2026, 9, 1)}),
        }
        for name, (months, pledges) in cases.items():
            with self.subTest(name):
                if months:
                    self.save_filings(months=months)
                if pledges is not None:
                    self.save_pledges(**pledges)
                check = self.check()
                self.assertEqual(check.flags, [])
                self.assertEqual(len(check.unchecked), 2 if pledges is None else 1)
                self.assertEqual(self.call(check), ("Hold, don't add", "Wait"))

    def test_pledging_over_a_quarter_of_promoter_shares_is_a_red_flag(self):
        self.save_filings()
        for percent, holding, flags in (("25.00", "1000", 0), ("25.10", "1000", 1), ("", "0", 0)):
            with self.subTest(percent=percent, holding=holding):
                self.save_pledges(percent, holding)
                check = self.check()
                self.assertEqual((len(check.flags), check.unchecked), (flags, []))

    def test_file_saved_from_excel_is_skipped_and_reported(self):
        self.save("filings.csv", [dict.fromkeys(redflags.FILING_COLUMNS, "01-10-2026 18:23")])
        filings, _, problems = redflags.read_saved(self.folder)
        self.assertEqual((len(filings), len(problems)), (0, 1))
        self.assertIn("filings.csv", problems[0])


def weekly(*latest):
    """60 weekly (day, price) pairs up to yesterday: all 100, except the `latest` ones."""
    values = [100] * (60 - len(latest)) + list(latest)
    return [(TODAY - timedelta(days=1 + 7 * weeks_ago), value)
            for weeks_ago, value in enumerate(reversed(values))][::-1]


def stock_reply(*latest):
    """What Alpha Vantage sends for weekly prices."""
    rows = [f"{day},0,0,0,{price},{price},0,0\r\n" for day, price in reversed(weekly(*latest))]
    return "timestamp,open,high,low,close,adjusted close,volume,dividend amount\r\n" + "".join(rows)


def fund_reply(*latest):
    """What mfapi.in sends."""
    return json.dumps({"data": [{"date": f"{day:%d-%m-%Y}", "nav": str(nav)}
                                for day, nav in reversed(weekly(*latest))]})


class PriceTest(FolderTest):
    def update(self, symbols, replies, funds=()):
        """Runs prices.update with `replies` by symbol or fund code. Returns what was asked for, and the problems."""
        asked = []

        def fetch(url):
            query = parse_qs(urlsplit(url).query)
            asked.append(query["symbol"][0] if "symbol" in query else int(urlsplit(url).path.split("/")[-1]))
            if isinstance(reply := replies[asked[-1]], Exception):
                raise reply
            return reply

        with (patch.object(prices, "_fetch", fetch), patch.object(prices.time, "sleep"),
              contextlib.redirect_stdout(io.StringIO())):
            return asked, prices.update(self.folder, symbols, funds, "MYKEY", TODAY, first_result=TODAY)

    def test_oldest_prices_are_updated_first_until_the_daily_limit(self):
        for symbol, days_ago in (("FRESH", 0), ("OLD", 1), ("OLDER", 3), ("OLDEST", 5)):
            path = self.folder / f"{symbol}.csv"
            path.write_text("saved earlier")
            os.utime(path, (datetime(2026, 12, 23 - days_ago, 12).timestamp(),) * 2)
        limit = '{"Information": "We have detected your API key as MYKEY and our rate limit is 25 requests per day."}'
        asked, problems = self.update(["FRESH", "OLD", "OLDER", "OLDEST", "NEW"], {
            "NEW.BSE": stock_reply(), "OLDEST.BSE": stock_reply(), "OLDER.BSE": limit})
        self.assertEqual(asked, ["NEW.BSE", "OLDEST.BSE", "OLDER.BSE"])
        self.assertEqual(len(prices.read_stock(self.folder, "OLDEST", TODAY)), 60)
        self.assertEqual((self.folder / "OLDER.csv").read_text(), "saved earlier")
        self.assertEqual(len(problems), 1)
        self.assertIn("No new prices for OLDER, OLD.", problems[0])
        self.assertNotIn("MYKEY", problems[0])

    def test_one_bad_reply_does_not_stop_the_rest(self):
        unknown = '{"Error Message": "Invalid API call. Please retry or visit the documentation."}'
        _, problems = self.update(["ODD", "DEMO"], {
            "ODD.BSE": unknown, "DEMO.BSE": stock_reply(), 1: '{"data": []}', 2: fund_reply(), 3: OSError("offline")},
            funds=[1, 2, 3])
        self.assertEqual({path.name for path in self.folder.iterdir()}, {"DEMO.csv", "ODD.csv", "2.json"})
        self.assertEqual(len(problems), 3)

    def test_prices_over_a_week_old_are_not_used(self):
        (self.folder / "DEMO.csv").write_text(stock_reply())  # up to yesterday
        for days, used in ((6, True), (7, False)):
            self.assertEqual(bool(prices.read_stock(self.folder, "DEMO", TODAY + timedelta(days=days))), used)

    def test_unit_split_in_a_fund_is_not_a_crash(self):
        rows = [("22-12-2026", "10.1"), ("21-12-2026", "100"), ("18-12-2026", "98")]
        levels = prices.parse_fund(json.dumps({"data": [{"date": day, "nav": nav} for day, nav in rows]}))
        self.assertEqual([round(level, 2) for _, level in levels], [1, 1.02, 1.02])


class DipTest(unittest.TestCase):
    def find(self, stock, *funds):
        names = ("Nifty IT", "Nifty 500")[-len(funds):]
        return dips.find([prices.Week(day, price, price) for day, price in weekly(*stock)], list(zip(names, funds)))

    def test_finds_what_explains_a_fall(self):
        flat, slow = weekly(), (97, 94, 90)
        cases = {
            "9% isn't a dip": ((97, 94, 91), [flat], ("", False)),
            "the market fell half as much": (slow, [weekly(98, 96, 95)], ("market", False)),
            "the market fell less than half as much": (slow, [weekly(98, 97, 96)], ("own", False)),
            "the market fell 9 points less": ((95, 90, 85, 80, 75), [weekly(97, 94, 91, 87, 84)], ("market", False)),
            "the market fell 10 points less": ((95, 90, 85, 80, 75), [weekly(97, 94, 91, 88, 85)], ("own", False)),
            "sector and market": (slow, [weekly(*slow), weekly(*slow)], ("market", False)),
            "only the sector": (slow, [weekly(*slow), flat], ("sector", False)),
            "only the market, so not the sector": (slow, [flat, weekly(*slow)], ("own", False)),
            "8% in a week": ((92,), [flat], ("own", True)),
            "8% in a week with the market": ((92,), [weekly(96)], ("market", False)),
            "a week of its own in a market fall": ((90, 89, 88), [weekly(100, 94, 94)], ("own", True)),
            "a sharp week 3 weeks ago": ((88,) * 4, [flat], ("own", True)),
            "a sharp week 4 weeks ago": ((88,) * 5, [flat], ("own", False)),
            "mostly recovered": ((88, 95), [flat], ("", False)),
            "the fund's latest price isn't out yet": ((88,), [flat[:-1]], ("unclear", True)),
            "only the sector's isn't": (slow, [flat[:-1], weekly(*slow)], ("market", False)),
            "halved, so maybe a bonus": ((50,), [flat], ("", True)),
            "halved 5 weeks ago": ((50,) * 6, [flat], ("", False)),
        }
        for name, (stock, funds, expected) in cases.items():
            with self.subTest(name):
                dip = self.find(stock, *funds)
                self.assertEqual((dip.cause, dip.sharp_fall), expected)
                self.assertEqual(dip.facts.startswith("can't say"), name.startswith("halved"))

    def test_only_a_strong_company_in_a_market_dip_says_dont_worry(self):
        clean, flagged = redflags.Check(), redflags.Check(flags=[redflags.Item("the CFO resigned")])
        unfinished = redflags.Check(unchecked=["filings"])
        cases = [
            ("Strong", "Fair", "market", clean, "Strong company, just a dip."),
            ("Strong", "Fair", "market", flagged, "read the red flags below"),
            ("Strong", "Fair", "market", unfinished, "Finish the red-flag checks below"),
            ("Strong", "Fair", "sector", clean, "its whole sector is down"),
            ("Strong", "Fair", "market with serious news", clean, "unless the serious news below says otherwise"),
            ("Strong", "Fair", "market with a weaker quarter", clean, "a dip, but look at its latest quarter first"),
            ("Strong", "Fair", "own with a weaker quarter", clean, "Its latest quarter was weaker"),
            ("Strong", "Fair", "own", clean, "look into this before you buy more"),
            ("Strong", "Fair", "unclear", clean, "can't tell whether it's just a dip"),
            ("Strong", "Expensive", "", clean, "Don't chase it. On today's figures, it would be fairly priced at about "
                                               "₹1,235 or less."),
            ("Strong", "Expensive", "own", clean, "wait before you buy more. On today's figures, it would be"),
            ("Average", "Cheap", "market", clean, "don't count on this being just a dip"),
            ("Weak", "Cheap", "market", clean, "Avoid it, or consider selling."),
            ("Weak", "Cheap", "", clean, "the business doesn't back this rally"),
            ("No call", "Cheap", "market", clean, ""),
        ]
        for business, price, cause, check, expected in cases:
            with self.subTest(business=business, price=price, cause=cause, check=check):
                cause, _, extra = cause.partition(" with ")
                result = Result(business, price, watch="No call" if business == "No call" else "",
                                fair_at=1234.6 if price == "Expensive" else None,
                                weaker_quarter=extra == "a weaker quarter")
                dip = dips.Dip("", cause, rally=0 if cause else 12)
                text = " ".join(dips.message(make_company(), result, check, dip, extra == "serious news"))
                self.assertIn(expected, text)
                self.assertEqual(bool(text), bool(expected))
                self.assertEqual("don't worry" in text, expected == "Strong company, just a dip.")


class RecordTest(FolderTest):
    def read(self, stock, fund, calls):
        """Its result for replies with weekly prices up to 22 December, a Tuesday, and {day: call}."""
        for folder in ("prices", "results/DEMO"):
            (self.folder / folder).mkdir(parents=True)
        (self.folder / "prices" / "DEMO.csv").write_text(stock)
        (self.folder / "prices" / "147625.json").write_text(fund)
        for day, call in calls.items():
            result = report.Report("DEMO", "Demo & Co", f"2026-{day}", watch=call)
            (self.folder / "results" / "DEMO" / f"2026-{day}.json").write_text(json.dumps(vars(result)))
        found, odd = record.read(self.folder)
        return {call: (f"{line.start:%m-%d}", line.weeks, round(line.stock, 3), round(line.fund, 3))
                for call, lines in found.items() for line in lines}, odd

    def test_counts_only_the_weeks_a_call_stood(self):
        found, _ = self.read(
            stock_reply(100, 110, 99, 110, 120, 130, 143), fund_reply(100, 102, 102, 102, 90, 100, 110), {
                "11-10": "Buy",
                "11-12": "Avoid", "11-16": "Buy",  # changed back before the week ended on the 17th
                "11-23": "Avoid",  # nothing was checked for 8 days before the week that starts on 1 December
                "12-07": "No call",
                "12-15": "Buy"})
        self.assertEqual(found, {"Buy": ("11-10", 3, 1.089, 1.122), "Avoid": ("11-24", 1, 1.111, 1)})

    def test_leaves_out_weeks_that_cannot_be_compared(self):
        fund = json.loads(fund_reply())
        del fund["data"][0]  # its price for 22 December isn't out yet
        found, odd = self.read(stock_reply(100, 50, 55, 66), json.dumps(fund), {
            "12-01": "Wait", "12-08": "Wait", "12-15": "Wait"})
        self.assertEqual(found, {"Wait": ("12-08", 1, 1.1, 1)})
        self.assertEqual(odd, [("Demo & Co", date(2026, 12, 8), -50)])


def rbi_page(*releases):
    """RBI's list of (day, title), under the day each came out, after the form that asks for a year."""
    rows = "".join(f'<td class="tableheader"><b>{day:%b %d, %Y}</b></td>'
                   f"<a class='link2' href=BS_PressReleaseDisplay.aspx?prid={number}>{title}</a>"
                   for number, (day, title) in enumerate(releases))
    return f'<input type="hidden" name="__VIEWSTATE" id="__VIEWSTATE" value="abc" />{rows}'.encode()


def feed(*stories):
    """An RSS feed of (day, title), with BusinessLine's article numbers."""
    items = "".join(f"<item><title>{title}</title><link>https://example.com/article{71_000_000 + number}.ece</link>"
                    f"<pubDate>{day:%a, %d %b %Y} 10:00:00 +0530</pubDate></item>"
                    for number, (day, title) in enumerate(stories))
    return f"<rss><channel>{items}</channel></rss>".encode()


class NewsTest(FolderTest):
    def update(self, today=TODAY, **replies):
        """Runs news.update with a reply, or an error, for each of rbi, sebi and businessline."""
        asked = []

        def fetch(url, form=None):
            source = next(source for source in replies if source in url)
            asked.append(source)
            if isinstance(replies[source], Exception):
                raise replies[source]
            return replies[source]

        with patch.object(news, "_fetch", fetch), contextlib.redirect_stdout(io.StringIO()):
            return asked, news.update(self.folder, today)

    def test_headline_has_to_be_about_this_company(self):
        cases = [
            ("HDFCBANK", "HDFC Bank Ltd", "HDFC Bank shares slip as sellers dominate", True),
            ("HDFCBANK", "HDFC Bank Ltd", "HDFC Life names a new CEO", False),
            ("SBIN", "State Bank of India", "SBI eyes ₹10,000-crore bond issue", True),
            ("SBIN", "State Bank of India", "SBI Life names a new CEO", False),
            ("BANKINDIA", "Bank of India", "Reserve Bank of India holds rates", False),
            ("MARUTI", "Maruti Suzuki India Ltd", "Maruti Suzuki’s production at risk", True),
            ("SAIL", "Steel Authority of India Ltd", "SAIL shares jump", True),
            ("SAIL", "Steel Authority of India Ltd", "Sail through the next storm", False),
        ]
        for symbol, name, title, expected in cases:
            with self.subTest(title=title, symbol=symbol):
                self.assertEqual(names.in_headline(title, symbol, name), expected)

    def test_only_serious_steps_against_this_company_are_red_flags(self):
        action = "Supervisory Action against Demo Bank Limited under Section 35A of the Banking Regulation Act, 1949"
        relaxed = "Action against Demo Bank Ltd., under section 35 A - Partial Relaxation"
        cases = {  # titles, newest first
            "restrictions": ([action], (1, 0)),
            "restrictions, partly relaxed": ([relaxed, action], (1, 1)),
            "restrictions, since removed": (["Removal of Supervisory Restrictions: Demo Bank Limited", action], (0, 2)),
            "a routine fine": (["RBI imposes monetary penalty on Demo Bank Limited"], (0, 1)),
            "another company with a longer name": ([action.replace("Bank", "Bank Securities")], (0, 0)),
            "maybe a group company": (["RBI cancels the Licence of DemoBank Payments Limited"], (0, 1)),
        }
        for name, (titles, expected) in cases.items():
            with self.subTest(name):
                stories = [news.Story(TODAY - timedelta(days=i), title, "") for i, title in enumerate(titles)]
                saved = {source: news.Saved() for source in news.KEEP} | {"RBI": news.Saved(stories)}
                check = redflags.Check()
                news.check_regulators(check, "DEMOBANK", "Demo Bank Ltd", saved, TODAY)
                self.assertEqual((len(check.flags), len(check.look)), expected)

    def test_what_could_not_be_downloaded_is_never_shown_as_checked(self):
        cut_off = rbi_page((date(2026, 12, 20), "RBI imposes monetary penalty on Demo Limited"))
        asked, problems = self.update(rbi=cut_off, sebi=OSError("offline"), businessline=feed((TODAY, "Demo wins order")))
        self.assertEqual(len(problems), 2)
        self.assertIn("isn't complete", problems[0])
        saved = news.read_saved(self.folder, TODAY)
        check = redflags.Check()
        news.check_regulators(check, "DEMO", "Demo Ltd", saved, TODAY)
        self.assertEqual(check.checked, ["RBI press releases: none saved, so they weren't checked",
                                         "SEBI orders: none saved, so they weren't checked"])

    def test_downloads_at_most_once_an_hour_and_reports_gaps(self):
        def releases(year, *days):
            return rbi_page(*((day, "Money Market Operations") for day in (date(year, 1, 2), *days)))

        def covered(today):
            check = redflags.Check()
            news.check_regulators(check, "DEMO", "Demo Ltd", news.read_saved(self.folder, today), today)
            return check.checked

        first, next_day, later = date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 20)
        for today, sebi_from, expected in (
                (first, date(2026, 11, 26), "from 27 Nov 2026 to 01 Dec 2026, and only some from before that"),
                (next_day, date(2026, 11, 27), "from 27 Nov 2026 to 02 Dec 2026, and only some from before that"),
                (later, date(2026, 12, 15), "from 16 Dec 2026 to 20 Dec 2026, and only some from before that")):
            with self.subTest(today):
                replies = dict(rbi=releases(2026) if today != first else releases(2025, date(2026, 1, 2)),
                               sebi=feed((sebi_from, "An order")), businessline=feed((sebi_from, "Demo wins order")))
                asked, problems = self.update(today, **replies)
                self.assertEqual((asked.count("rbi"), problems), (3 if today == first else 2, []))
                self.assertEqual(self.update(today, **replies)[0], [])
                self.assertEqual(covered(today), [
                    f"RBI press releases from {today - news.LOOK_BACK:%d %b %Y} to {today:%d %b %Y}",
                    f"SEBI orders {expected}"])
        two_hours_ago = datetime.now().timestamp() - 7200
        for path in self.folder.iterdir():
            os.utime(path, (two_hours_ago,) * 2)
        asked, _ = self.update(later, **replies)
        self.assertEqual([asked.count(source) for source in ("rbi", "sebi", "businessline")], [2, 1, 4])

    def test_old_story_with_a_new_date_is_dropped(self):
        new = [news.Story(TODAY, "", f"https://example.com/article{71_000_000 + i}.ece") for i in range(5)]
        old = news.Story(TODAY, "", "https://example.com/article65000000.ece")
        self.assertEqual(news.drop_old([*new, old]), new)


def thread(number, title, *posts):
    """What ValuePickr sends for a thread with these (day, HTML) posts, oldest first."""
    def time(day):
        return f"{day}T06:30:00.000Z"

    return json.dumps({
        "id": number, "title": title, "posts_count": len(posts),
        "created_at": time(posts[0][0]), "last_posted_at": time(posts[-1][0]),
        "timeline_lookup": [[position, (TODAY - day).days] for position, (day, _) in enumerate(posts, 1)],
        "post_stream": {"posts": [
            {"post_number": position, "post_type": 1, "hidden": False, "username": f"member{position}",
             "created_at": time(day), "cooked": text, "actions_summary": [{"id": 2, "count": position}]}
            for position, (day, text) in enumerate(posts, 1)]}}).encode()


def thread_list(*threads):
    """ValuePickr's list of (number, title in its web address, day of the last post)."""
    return "".join(f"<url><loc>{forum.SITE}/t/{title}/{number}</loc>\n<lastmod>{day}T06:30:00Z</lastmod></url>"
                   for number, title, day in threads).encode()


class ForumTest(FolderTest):
    VIEW = "The order book covers three years of sales and margins are improving, so I keep adding on every fall. "

    def update(self, replies, today=TODAY, stocks=None):
        """Runs forum.update with `replies` by path. Returns what was asked for, and the problems."""
        asked = []

        def fetch(path):
            asked.append(path)
            if isinstance(reply := replies[path], Exception):
                raise reply
            return reply

        with patch.object(forum, "_fetch", fetch), contextlib.redirect_stdout(io.StringIO()):
            return asked, forum.update(self.folder, stocks or {"RAYMOND": "Raymond Ltd"}, today)

    def test_thread_has_to_be_about_this_company(self):
        cases = [
            ("HDFCBANK", "HDFC Bank Ltd", "HDFC Bank Ltd - we understand your world", True),
            ("HDFCBANK", "HDFC Bank Ltd", "CSB BANK - will it become next HDFC Bank?", False),
            ("COALINDIA", "Coal India Ltd", "Curious Case of Coal India", True),
            ("BSE", "BSE Ltd", "Bombay Stock Exchange (BSE Ltd): Bet on Financialization?", True),
            ("TRIDENT", "Trident Ltd", "TRIDENT - World’s Largest Integrated Textile Manufacturer", True),
            ("PNB", "Punjab National Bank", "PNB Gilts an opportunity in queue..?", False),
            ("M&M", "Mahindra & Mahindra Ltd", "Mahindra Logistics", False),
            ("LICI", "Life Insurance Corporation of India", "LIC Hosuing Finance-After the Scam", False),
        ]
        for symbol, name, title, expected in cases:
            with self.subTest(title=title, symbol=symbol):
                self.assertEqual(names.thread_rank(title, symbol, name) is not None, expected)

    def test_wrong_guesses_are_remembered_and_nothing_is_read_twice(self):
        yesterday, tomorrow = TODAY - timedelta(days=1), TODAY + timedelta(days=1)
        lifestyle, raymond = "/t/1/999999.json", "/t/2/999999.json"
        replies = {
            forum.ALL_THREADS: thread_list((1, "raymond-lifestyle-core-business-demerged", TODAY),
                                           (2, "raymond-the-complete-man", yesterday),
                                           (3, "nmdc-value-or-cyclical", TODAY)),
            forum.RECENT_THREADS: thread_list((1, "raymond-lifestyle-core-business-demerged", tomorrow)),
            lifestyle: thread(1, "Raymond Lifestyle - Core business Demerged", (TODAY, self.VIEW)),
            raymond: thread(2, "Raymond - The Complete Man", (yesterday, self.VIEW))}
        self.assertEqual(self.update(replies), ([forum.ALL_THREADS, lifestyle, raymond], []))
        self.assertEqual(forum.find(self.folder, "RAYMOND").title, "Raymond - The Complete Man")
        self.assertEqual(self.update(replies), ([], []))
        self.assertEqual(self.update(replies, tomorrow), ([forum.RECENT_THREADS], []))
        replies[forum.RECENT_THREADS] = thread_list((2, "raymond-the-complete-man", tomorrow))
        self.assertEqual(self.update(replies, tomorrow + timedelta(days=1)), ([forum.RECENT_THREADS, raymond], []))

    def test_only_recent_posts_that_say_something_are_shown(self):
        quoted = '<aside class="quote"><blockquote><p>Sell it all.</p></blockquote></aside>'
        replies = {forum.ALL_THREADS: thread_list((2, "raymond-the-complete-man", TODAY)), "/t/2/999999.json": thread(
            2, "Raymond - The Complete Man",
            (TODAY - timedelta(days=500), f"<p>Too old. {self.VIEW}</p>"),
            (TODAY - timedelta(days=40), f"<p>{'Buy. ' * 80}</p>"),
            (TODAY - timedelta(days=3), "<p>Thanks for sharing!</p>"),
            (TODAY, f"{quoted}<p>I disagree. {self.VIEW}</p>\n<table><tr><td>42</td></tr></table>"))}
        self.update(replies)
        found = forum.find(self.folder, "RAYMOND")
        self.assertEqual(found.activity,
                         "2 posts in the 30 days to 23 Dec 2026, against less than one a month over the last year.")
        (_, author, likes, newest, link), (*_, older, _) = found.posts
        self.assertEqual((author, likes, link), ("member4", 4, f"{forum.SITE}/t/2/4"))
        self.assertEqual(newest, f"I disagree. {self.VIEW}".strip())
        self.assertLessEqual(len(older), forum.MAX_LENGTH)
        self.assertTrue(older.endswith("Buy…"), older)

    def test_a_failure_keeps_the_saved_posts_and_the_other_stocks(self):
        stocks = {"RAYMOND": "Raymond Ltd", "NMDC": "NMDC Ltd"}
        replies = {
            forum.ALL_THREADS: thread_list((2, "raymond-the-complete-man", TODAY),
                                           (3, "nmdc-value-or-cyclical", TODAY)),
            "/t/2/999999.json": b"{}", "/t/3/999999.json": thread(3, "NMDC-Value or Cyclical?", (TODAY, self.VIEW))}
        _, problems = self.update(replies, stocks=stocks)
        self.assertEqual((len(problems), len(forum.find(self.folder, "NMDC").posts)), (1, 1))
        self.assertIn("RAYMOND", problems[0])
        _, problems = self.update({forum.RECENT_THREADS: OSError("offline")}, TODAY + timedelta(days=1), stocks)
        self.assertEqual((len(problems), len(forum.find(self.folder, "NMDC").posts)), (1, 1))

    def test_a_pasted_address_is_used_whatever_the_thread_is_called(self):
        replies = {forum.ALL_THREADS: thread_list((2, "raymond-the-complete-man", TODAY),
                                                  (9, "a-suiting-story", TODAY)),
                   "/t/2/999999.json": thread(2, "Raymond - The Complete Man", (TODAY, self.VIEW)),
                   "/t/9/999999.json": thread(9, "A suiting story", (TODAY, self.VIEW))}
        for address, expected in ((f"{forum.SITE}/t/a-suiting-story/9/41?u=me", "A suiting story"),
                                  ("", "Raymond - The Complete Man"), (f"{forum.SITE}/t/9", "A suiting story")):
            with self.subTest(address):
                forum.choose(self.folder, "RAYMOND", address)
                self.update(replies)
                self.assertEqual(forum.find(self.folder, "RAYMOND").title, expected)
        for address in ("Raymond", f"{forum.SITE}/c/stock-opportunities/9", "https://example.com/t/a-suiting-story/9"):
            with self.subTest(address), self.assertRaises(ValueError):
                forum.choose(self.folder, "RAYMOND", address)


class CompanyTest(FolderTest):
    def test_a_clear_name_is_enough_and_the_rest_is_a_choice(self):
        listed = [companies.Company(*row) for row in (
            ("HDFCBANK", "HDFC Bank Limited"), ("SBIN", "State Bank of India"),
            ("ETERNAL", "Eternal Limited", ("ZOMATO", "Zomato Limited")),
            ("HDFCLIFE", "HDFC Life Insurance Company Limited"), ("ASIANPAINT", "Asian Paints Limited"),
            ("ABCAPITAL", "Aditya Birla Capital Limited"), ("ABCIND", "ABC Industries (India) Limited"),
            ("MONTEIL", "Monteil Limited", ("LAL", "Lorenzini Apparels Limited")), ("LAL", "Lal Limited"),
            ("JINDALSTEL", "Jindal Steel Limited", ("Jindal Steel & Power Limited",)),
            ("INDHOTEL", "The Indian Hotels Company Limited"), ("TENNIND", "Tenneco Clean Air India Limited"),
            ("ITC", "ITC Limited"), ("ITCHOTELS", "ITC Hotels Limited"))]
        for typed, chosen, found in (
                ("hdfcbank", "HDFCBANK", ["HDFCBANK"]), ("The HDFC Bank Ltd.", "HDFCBANK", ["HDFCBANK"]),
                ("asain paints", "ASIANPAINT", ["ASIANPAINT"]), ("asain pants", None, ["ASIANPAINT"]),
                ("sbi bank", "SBIN", ["SBIN"]), ("taj hotels", "INDHOTEL", ["INDHOTEL"]),  # a brand
                ("zomato", "ETERNAL", ["ETERNAL"]), ("lorenzini", "MONTEIL", ["MONTEIL"]),  # old names
                ("LAL", None, ["LAL", "MONTEIL"]),  # one company's symbol now, and another's before
                ("ITC Limited (ITC)", "ITC", ["ITC", "ITCHOTELS"]),  # one of the page's suggestions
                ("jindal steel and power", "JINDALSTEL", ["JINDALSTEL"]),
                ("jindal power", None, ["JINDALSTEL"]), ("air india", None, ["TENNIND"]),  # those are other companies
                ("HDFC", None, ["HDFCBANK", "HDFCLIFE"]), ("hfdc", None, ["HDFCBANK", "HDFCLIFE"]),
                ("hdfc securities", None, ["HDFCBANK", "HDFCLIFE"]), ("ABC Ltd", None, ["ABCIND", "ABCAPITAL"]),
                ("new co", None, []), ("Ltd", None, []), ("", None, [])):
            with self.subTest(typed):
                best = companies.choose(typed, listed)
                self.assertEqual(best and best.symbol, chosen)
                self.assertEqual([company.symbol for _, company in companies.search(typed, listed)], found)

    def test_a_name_in_a_file_has_to_be_exact(self):
        """Nobody checks that choice, so a similar company isn't good enough."""
        listed = [companies.Company(*row) for row in (
            ("ITC", "ITC Limited"), ("ITCHOTELS", "ITC Hotels Limited"), ("ISFT", "IntraSoft Technologies Limited"),
            ("ONGC", "Oil and Natural Gas Corporation Limited"), ("ETERNAL", "Eternal Limited", ("Zomato Limited",)),
            ("TMPV", "Tata Motors Passenger Vehicles Limited", ("Tata Motors Limited",)),
            ("TMCV", "Tata Motors Limited"),
            ("CHEMBOND", "Chembond Chemicals Limited"), ("CHEMBONDCH", "Chembond Chemicals Limited"))]
        for name, symbol in (("ITC LTD", "ITC"), ("Oil & Natural Gas Corpn Ltd", "ONGC"), ("Zomato Ltd", "ETERNAL"),
                             ("Tata Motors Ltd", "TMCV"), ("ISF Ltd", None), ("Chembond Chemicals Ltd", None)):
            with self.subTest(name):
                found = companies.named(name, listed)
                self.assertEqual(found and found.symbol, symbol)

    def test_list_has_ordinary_shares_with_their_old_names(self):
        text = io.StringIO()
        csv.writer(text).writerows([
            ("symbol", "name", "isin", "market_cap", "delisted", "sector", "industry"),
            ("SMALL.NS", "Small Limited", "INE001A01011", "Small Cap", "False", "Financials", "Banks"),
            ("ESCORTS.NS", "Escorts Limited", "INE042A01014", "Mid Cap", "False", "Industrials", "Machinery"),
            ("ETERNAL.NS", "Eternal Limited", "INE758T01015", "Large Cap", "False", "Communication Services", "Media"),
            ("BIG.NS", "Big Bank Limited", "INE003A01016", "Large Cap", "False", "Financials", "Banks"),
            ("GOLDFUND.NS", "Gold Fund", "INF204KB17I5", "", "False", "", ""),
            ("ZOMATO.NS", "Zomato Limited", "INE758T01015", "", "True", "", ""),
            ("GONE.NS", "Gone Limited", "INE002A01018", "", "True", "", "")])
        self.assertEqual(companies.parse([text.getvalue().encode()]), [
            ("ETERNAL", "Eternal Limited", ("ZOMATO", "Zomato Limited"), "INE758T01015", "Communication Services", ""),
            ("BIG", "Big Bank Limited", (), "INE003A01016", "Banks", "yes"),
            ("ESCORTS", "Escorts Kubota Limited", ("Escorts Limited",), "INE042A01014", "", ""),  # its old name's there
            ("SMALL", "Small Limited", (), "INE001A01011", "", "yes")])

    def test_list_is_renewed_weekly_and_a_failure_keeps_the_old_one(self):
        shipped, saved = self.folder / "companies.csv", self.folder / "data" / "companies.csv"
        shipped.write_text(f"# Made on {TODAY - timedelta(days=7)}\n"
                           "symbol,name,former,isin,sector,financial\nOLD,Old Limited,,,,\n")
        files = [f"symbol,name,isin,market_cap,delisted,sector\n{symbol}.NS,A Limited,INE001A01011,,False,\n".encode()
                 for symbol in ("NEW", "TOO")]

        def update(day, replies, fewest=2):
            with (patch.object(companies, "SHIPPED", shipped), patch.object(companies, "FEWEST", fewest),
                  patch.object(companies, "_fetch", side_effect=replies) as fetch,
                  contextlib.redirect_stdout(io.StringIO())):
                companies.update(saved.parent, day)
                return [company.symbol for company in companies.read(saved.parent)], fetch.called

        self.assertEqual(update(TODAY - timedelta(days=1), files), (["OLD"], False))
        self.assertEqual(update(TODAY, OSError("offline")), (["OLD"], True))
        self.assertEqual(update(TODAY, [b"<html>Not found</html>"] * 2), (["OLD"], True))
        self.assertEqual(update(TODAY, files, fewest=3), (["OLD"], True))
        self.assertEqual(update(TODAY, files), (["NEW", "TOO"], True))
        self.assertEqual(update(TODAY + timedelta(days=6), files), (["NEW", "TOO"], False))
        saved.write_text("")
        self.assertEqual(update(TODAY + timedelta(days=6), OSError("offline")), (["OLD"], True))


class HoldingsTest(FolderTest):
    IN_FILE = "in your broker's file"

    def test_reads_both_brokers_files(self):
        """The tables start in different places, numbers can be text, and pledged shares are still yours."""
        groww = ["Stock Name", "ISIN", "Quantity", "Average buy price", "Buy value", "Closing price"]
        zerodha = [None, "Symbol", "ISIN", "Quantity Available", "Quantity Discrepant", "Quantity Long Term",
                   "Quantity Pledged (Margin)", "Quantity Pledged (Loan)", "Average Price", "Previous Closing Price"]
        for broker, sheets, expected in (
                ("Groww", {"Holdings": {
                    1: ["Name", "A Person"], 12: groww, 13: ["DEMO LTD", "INE001A01011", "1,250", "1,495.25", 1, 1500],
                    14: ["SOLD LTD", "INE002A01018", 0, 10, 0, 10], 15: ["Total", None, 1250]}},
                 ("DEMO LTD", "INE001A01011", (1250, 1495.25, 1500, self.IN_FILE))),
                ("Zerodha", {
                    "Equity": {23: zerodha, 24: [None, "DEMO", "INE001A01011", 5, 1, 4, 3, 2, 100, 110]},
                    "Mutual Funds": {23: zerodha, 24: [None, "FUND", "INF204KB17I5", 7, 0, 0, 0, 0, 10, 11]}},
                 ("DEMO", "INE001A01011", (11, 100, 110, self.IN_FILE)))):
            with self.subTest(broker):
                workbook = io.BytesIO()
                write_workbook(workbook, sheets)
                self.assertEqual(holdings.read_file(workbook), (broker, [expected]))

    def test_a_new_file_replaces_the_same_brokers_and_what_you_typed(self):
        def owned_after(broker, *holding):
            held = {"DEMO": holdings.Holding(*holding, self.IN_FILE)} if holding else {}
            holdings.save_broker(self.folder, broker, held, [], TODAY)
            return holdings.owned(holdings.read(self.folder)).get("DEMO")

        holdings.save_typed(self.folder, "DEMO", "5", "", TODAY)
        self.assertEqual(owned_after("Groww", 10, 100, 120), (10, 100, 120, self.IN_FILE))
        self.assertEqual(owned_after("Zerodha", 30, 200, 130), (40, 175, 130, self.IN_FILE))
        self.assertEqual(owned_after("Groww"), (30, 200, 130, self.IN_FILE))


class CommandTest(NseFilesTest):
    def setUp(self):
        super().setUp()
        patchers = [patch.object(module, "_fetch", side_effect=OSError("offline"))
                    for module in (news, forum, companies)]
        self.fetch_news, *_ = [patcher.start() for patcher in patchers]
        for patcher in patchers:
            self.addCleanup(patcher.stop)
        self.data, self.folder = self.folder, self.folder / "nse"
        for folder in (self.folder, self.data / "screener"):
            folder.mkdir()
        (self.data / "screener" / "DEMO.xlsx").touch()
        self.save_pledges()

    def run_command(self):
        output = io.StringIO()
        with (patch("sys.argv", ["analyser", "--data", str(self.data)]), patch.object(command, "date") as clock,
              patch.object(report, "parse_export", return_value=make_company(price=100)),
              contextlib.redirect_stdout(output)):
            clock.today.return_value = TODAY
            command.main()
        return output.getvalue()

    def test_prints_the_lowered_call_and_why(self):
        self.save_filings(("Resignation", "Resignation of Mr B as Chairman of the company"))
        output = self.run_command()
        for text in ("If you're watching: Wait", "Lowered because of the red flags", "Resignation of Mr B as Chairman"):
            self.assertIn(text, output)

    def test_prints_what_your_shares_are_worth(self):
        holdings.save_typed(self.data, "DEMO", "1500", "80", TODAY)
        output = self.run_command()
        for text in ("They're worth \u20b91,50,000 in all, which is \u20b930,000 (25%) more than you paid.",
                     "You own 1,500 shares, bought at \u20b980.00 on average. At \u20b9100.00 in its Screener export",
                     "  You own it: Hold, don't add\n"):
            self.assertIn(text, output)

    def test_explains_a_fall_with_new_prices(self):
        self.save_filings()
        (self.data / "alphavantage_key.txt").write_text("MYKEY\n")
        cases = {
            "with the market": ((97, 94, 90), (98, 96, 95), [
                "Strong company, just a dip.", "If you're watching: Buy", "P/E 13.5", "₹90.00 on 22 Dec is 10% below",
                "Rethink if the December-quarter results (due by 14 Feb 2027) show profit falling."]),
            "sharply, on its own": ((88,) * 4, (), [
                "look into this", "If you're watching: Wait", "Lowered because of its recent sharp fall."]),
            "the same, a week earlier": ((88,) * 5, (), ["look into this", "If you're watching: Buy"]),
        }
        for name, (stock, market, expected) in cases.items():
            with self.subTest(name), patch.object(prices, "_fetch") as fetch:
                shutil.rmtree(self.data / "prices", ignore_errors=True)
                fetch.side_effect = [stock_reply(*stock), fund_reply(*market)]
                output = self.run_command()
                for text in expected:
                    self.assertIn(text, output)

    def test_weekly_prices_are_kept_for_a_chart_unless_there_may_have_been_a_bonus(self):
        (self.data / "alphavantage_key.txt").write_text("MYKEY\n")
        for latest, expected in ((90,), [100] * 52 + [90]), ((50,) * 6, []):
            with self.subTest(latest), patch.object(prices, "_fetch") as fetch:
                shutil.rmtree(self.data / "prices", ignore_errors=True)
                fetch.side_effect = [stock_reply(*latest), fund_reply()]
                self.run_command()
                self.assertEqual(report.latest(self.data, "DEMO").closes, expected)

    def test_fund_prices_go_back_to_the_first_result(self):
        """Even one of a stock you've stopped tracking, because it's in the track record too."""
        (self.data / "alphavantage_key.txt").write_text("MYKEY\n")
        stopped = self.data / "results" / "STOPPED"
        stopped.mkdir(parents=True)
        for first, expected in (("2026-12-01", "2026-08-25"), ("2025-03-10", "2025-03-03")):
            (stopped / f"{first}.json").touch()
            with self.subTest(first), patch.object(prices, "_fetch") as fetch:
                shutil.rmtree(self.data / "prices", ignore_errors=True)
                fetch.side_effect = [stock_reply(), fund_reply()]
                self.run_command()
                self.assertEqual(parse_qs(urlsplit(fetch.call_args.args[0]).query), {"startDate": [expected]})

    def test_news_can_warn_but_only_a_regulator_can_lower_the_call(self):
        self.save_filings()
        (self.data / "alphavantage_key.txt").write_text("MYKEY\n")
        rbi = "Supervisory Action against Demo Limited under Section 45L of the Reserve Bank of India Act, 1934"
        cases = {
            "headline": ("Quiet week", "CBI probes Demo &amp;amp; two others", [
                "unless the serious news below says otherwise", "If you're watching: Buy",
                "Some recent headlines sound serious.", "CBI probes Demo & two others"]),
            "regulator": (rbi, "Demo wins order", [
                "read the red flags below", "If you're watching: Wait", "Lowered because of the red flags", "Demo wins order"]),
        }
        for name, (release, headline, expected) in cases.items():
            with self.subTest(name), patch.object(prices, "_fetch") as fetch:
                shutil.rmtree(self.data / "prices", ignore_errors=True)
                shutil.rmtree(self.data / "news", ignore_errors=True)
                fetch.side_effect = [stock_reply(97, 94, 90), fund_reply(98, 96, 95)]
                self.fetch_news.side_effect = lambda url, form=None: (
                    rbi_page((date(2025, 1, 2), ""), (date(2026, 1, 2), ""), (date(2026, 12, 1), release)) if "rbi" in url
                    else feed((TODAY, headline)))
                output = self.run_command()
                self.assertNotIn("don't worry", output)
                for text in expected:
                    self.assertIn(text, output)


def write_export(path, rows):
    write_workbook(path, {"Data Sheet": rows})


def write_workbook(path, sheets):
    """`sheets` has {row number: values} for each sheet's name. Text goes in shared strings, as Excel does it."""
    main = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rel = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    strings, names, links = [], [], []
    with zipfile.ZipFile(path, "w") as z:
        for sheet, (name, rows) in enumerate(sheets.items(), 1):
            names.append(f'<sheet name="{name}" r:id="rId{sheet}"/>')
            links.append(f'<Relationship Id="rId{sheet}" Target="worksheets/sheet{sheet}.xml"/>')
            xml_rows = []
            for number, values in rows.items():
                cells = []
                for column, value in enumerate(values):
                    ref = f"{chr(ord('A') + column)}{number}"
                    if isinstance(value, str):
                        strings.append(value.replace("&", "&amp;"))
                        cells.append(f'<c r="{ref}" t="s"><v>{len(strings) - 1}</v></c>')
                    elif value is not None:
                        cells.append(f'<c r="{ref}"><v>{value}</v></c>')
                xml_rows.append(f'<row r="{number}">{"".join(cells)}</row>')
            z.writestr(f"xl/worksheets/sheet{sheet}.xml",
                       f"<worksheet {main}><sheetData>{''.join(xml_rows)}</sheetData></worksheet>")
        z.writestr("xl/workbook.xml", f"<workbook {main} {rel}><sheets>{''.join(names)}</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   f"{''.join(links)}</Relationships>")
        z.writestr("xl/sharedStrings.xml", f"<sst {main}>{''.join(f'<si><t>{s}</t></si>' for s in strings)}</sst>")


YEARS = [None, 45382, 45747, 46112]  # 31 March 2024, 2025, 2026
EXPORT = {  # a young company's, so the first year is blank
    1: ["COMPANY NAME", "DEMO & CO LTD"],
    8: ["Current Price", 500],
    9: ["Market Capitalization", 1000],
    15: ["PROFIT & LOSS"],
    16: ["Report Date", *YEARS],
    17: ["Sales", None, 100, 120, 140],
    40: ["Quarters"],
    41: ["Report Date", 46022, 46112],
    42: ["Net profit", 4, 5],
    55: ["BALANCE SHEET"],
    56: ["Report Date", *YEARS],
    57: ["Reserves", None, 50, 60, 70],
    80: ["CASH FLOW:"],
    81: ["Report Date", *YEARS],
    82: ["Cash from Operating Activity", None, 8, 9, 10],
    90: ["PRICE:", None, 200, 210, 220],
    93: ["Adjusted Equity Shares in Cr", None, 1, 1, 2],
}


class ScreenerTest(unittest.TestCase):
    def test_young_company_with_blank_leading_years_stays_aligned(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "DEMO.xlsx"
            write_export(path, EXPORT)
            company = parse_export(path)
        self.assertEqual((company.name, company.price), ("DEMO & CO LTD", 500))
        self.assertEqual(company.years, [date(2024, 3, 31), date(2025, 3, 31), date(2026, 3, 31)])
        self.assertEqual(company.annual["Sales"], [100, 120, 140])
        self.assertEqual(company.annual["Reserves"], [50, 60, 70])
        self.assertEqual(company.shares, [1, 1, 2])
        self.assertEqual(company.quarterly["Net profit"], [4, 5])


if __name__ == "__main__":
    unittest.main()
