import contextlib
import csv
import io
import tempfile
import unittest
import zipfile
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from analyser import __main__ as command
from analyser import redflags
from analyser.banks import BankFigures, read_banks
from analyser.market import index_ratios, sector_ratio
from analyser.scorecard import hold_back, latest_due_quarter, rate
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


class ScorecardTest(unittest.TestCase):
    def test_strong_cheap_business_is_a_buy(self):
        result = rate(make_company(), TODAY, "Information Technology", ("Nifty IT", 20))
        self.assertEqual((result.business, result.price), ("Strong", "Cheap"))
        self.assertEqual((result.own, result.watch), ("Hold, OK to add", "Buy"))

    def test_expensive_needs_to_be_above_both_own_history_and_sector(self):
        company = make_company(market_cap=800)  # P/E 40
        self.assertEqual(rate(company, TODAY, "Healthcare", ("Sector", 50)).price, "Fair")
        self.assertEqual(rate(company, TODAY, "Healthcare", ("Sector", 20)).price, "Expensive")

    def test_two_weak_areas_make_a_weak_business(self):
        company = make_company(annual={"Borrowings": [200] * 6, "Cash from Operating Activity": [1] * 6})
        result = rate(company, TODAY)
        self.assertEqual((result.business, result.own, result.watch), ("Weak", "Consider selling", "Avoid"))

    def test_missing_latest_results_gives_no_call(self):
        company = make_company(quarters=[date(2025, 9, 30), date(2025, 12, 31), date(2026, 3, 31), date(2026, 6, 30)])
        result = rate(company, TODAY)
        self.assertEqual((result.own, result.watch), ("No call", "No call"))
        # March-quarter results get 60 days, so they aren't due in mid-May.
        self.assertEqual(latest_due_quarter(date(2027, 5, 15)), date(2026, 12, 31))

    def test_financial_companies_are_not_rated(self):
        self.assertEqual(rate(make_company(), TODAY, "Financial Services").watch, "Not rated")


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
        self.assertEqual({a.name: a.rating for a in result.areas},
                         {"Growth": "OK", "Returns": "Strong", "Bad loans": "Strong", "Capital": "Strong"})
        self.assertEqual((result.business, result.price, result.watch), ("Strong", "Fair", "Buy"))
        self.assertEqual(result.price_detail, "P/B 2.00 vs own 5y median 2.00 vs Nifty Bank 1.50")

    def test_good_past_years_do_not_hide_a_collapse(self):
        company = make_bank(**{"Net profit": [100, 108, 117, 252, 272, 60]})
        result = rate(company, TODAY, bank=self.FIGURES)
        self.assertEqual({a.name: a.rating for a in result.areas}["Returns"], "Weak")
        self.assertEqual(result.business, "Weak")

    def test_bank_figures_for_the_wrong_quarter_give_no_call(self):
        for quarter_end in (date(2026, 6, 30), date(2027, 9, 30)):  # one quarter behind, and a mistyped year
            with self.subTest(quarter_end):
                result = rate(make_bank(), TODAY, bank=BankFigures(quarter_end, 1.2, 0.4, 17))
                self.assertEqual((result.own, result.watch), ("No call", "No call"))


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


class RedFlagTest(FolderTest):
    """Files are laid out like NSE's downloads, with made-up rows."""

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
            (None, "Resignation", "Resignation of Mr B as Non- Executive, Non- Independent Director of the company"),
            (None, "Resignation", "Resignation of Mr D as Company Secretary of the company"),
            (None, "Credit Rating- Revision", "upgrade of its Issuer Default Rating"),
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

    def test_command_prints_the_lowered_call_and_why(self):
        data, self.folder = self.folder, self.folder / "nse"
        for folder in (self.folder, data / "screener"):
            folder.mkdir()
        (data / "screener" / "DEMO.xlsx").touch()
        self.save_filings(("Resignation", "Resignation of Mr B as Chairman of the company"))
        self.save_pledges()
        output = io.StringIO()
        with (patch("sys.argv", ["analyser", "--data", str(data)]), patch.object(command, "date") as clock,
              patch.object(command, "parse_export", return_value=make_company()), contextlib.redirect_stdout(output)):
            clock.today.return_value = TODAY
            command.main()
        for text in ("If you're watching: Wait", "Lowered because of the red flags", "Resignation of Mr B as Chairman"):
            self.assertIn(text, output.getvalue())


def write_export(path, rows):
    """Minimal workbook with a 'Data Sheet' tab using shared strings, as Excel does."""
    strings, xml_rows = [], []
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
    main = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rel = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {main} {rel}><sheets><sheet name="Data Sheet" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr("xl/sharedStrings.xml", f"<sst {main}>{''.join(f'<si><t>{s}</t></si>' for s in strings)}</sst>")
        z.writestr("xl/worksheets/sheet1.xml", f"<worksheet {main}><sheetData>{''.join(xml_rows)}</sheetData></worksheet>")


class ScreenerTest(unittest.TestCase):
    def test_young_company_with_blank_leading_years_stays_aligned(self):
        years = [None, 45382, 45747, 46112]  # 31 March 2024, 2025, 2026
        rows = {
            1: ["COMPANY NAME", "DEMO & CO LTD"],
            9: ["Market Capitalization", 1000],
            15: ["PROFIT & LOSS"],
            16: ["Report Date", *years],
            17: ["Sales", None, 100, 120, 140],
            40: ["Quarters"],
            41: ["Report Date", 46022, 46112],
            42: ["Net profit", 4, 5],
            55: ["BALANCE SHEET"],
            56: ["Report Date", *years],
            57: ["Reserves", None, 50, 60, 70],
            80: ["CASH FLOW:"],
            81: ["Report Date", *years],
            82: ["Cash from Operating Activity", None, 8, 9, 10],
            90: ["PRICE:", None, 200, 210, 220],
            93: ["Adjusted Equity Shares in Cr", None, 1, 1, 2],
        }
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "DEMO.xlsx"
            write_export(path, rows)
            company = parse_export(path)
        self.assertEqual(company.name, "DEMO & CO LTD")
        self.assertEqual(company.years, [date(2024, 3, 31), date(2025, 3, 31), date(2026, 3, 31)])
        self.assertEqual(company.annual["Sales"], [100, 120, 140])
        self.assertEqual(company.annual["Reserves"], [50, 60, 70])
        self.assertEqual(company.shares, [1, 1, 2])
        self.assertEqual(company.quarterly["Net profit"], [4, 5])


if __name__ == "__main__":
    unittest.main()
