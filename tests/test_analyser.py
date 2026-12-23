import tempfile
import unittest
import zipfile
from datetime import date
from pathlib import Path

from analyser.banks import BankFigures, read_banks
from analyser.market import index_ratios, sector_ratio
from analyser.scorecard import latest_due_quarter, rate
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


class SavedFilesTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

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
