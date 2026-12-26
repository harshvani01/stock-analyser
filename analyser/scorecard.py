"""Fundamentals scorecard and base call. Tune the cut-offs below."""
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from itertools import pairwise
from operator import sub
from statistics import mean, median

GROWTH_STRONG, GROWTH_WEAK = 0.12, 0.05  # yearly revenue and profit growth
ROCE_STRONG, ROCE_WEAK = 0.18, 0.10
DEBT_STRONG, DEBT_WEAK = 0.5, 1.5  # borrowings / equity
COVER_STRONG, COVER_WEAK = 5, 2  # profit before interest and tax / interest
CASH_STRONG, CASH_WEAK = 0.8, 0.5  # operating cash flow / net profit

# Banks use these, plus the growth cut-offs above on profit per share.
ROA_STRONG, ROA_WEAK = 0.015, 0.008  # net profit / total assets
NET_NPA_STRONG, NET_NPA_WEAK = 0.5, 1.5  # bad loans after provisions, % of loans
CAPITAL_STRONG, CAPITAL_WEAK = 16, 13  # total capital adequacy ratio, %

EXPENSIVE, CHEAP = 1.3, 0.8  # P/E (P/B for banks) against own 5-year median and sector
MIN_CHANGE, MAX_CHANGE = 0.75, 1.33  # price now / price in the export; outside these, it may be a bonus or split
LENDER_INTEREST_SHARE = 0.25  # interest / sales, used when industry is unknown

# These rows only add information. They never change the call.
QUARTER_FALL = 5  # %; if the latest quarter's profit fell this much on a year earlier, a dip message says so
ONE_OFF = 0.1  # change in other income / profit before tax a year earlier; from here on, profit is shown without it too
TARGET_RETURN, HORIZON = 0.12, 10  # "Growth needed" is for this return a year, over this many years
END_PE = 20  # the P/E it assumes by then, or the stock's own 5-year median if that's lower

STRONG, OK, WEAK = "Strong", "OK", "Weak"


@dataclass
class Area:
    name: str
    rating: str | None
    detail: str


@dataclass
class Result:
    business: str
    price: str | None = None
    price_detail: str = ""
    fair_at: float | None = None  # if it's Expensive, the highest share price at which it would be Fair
    own: str = "No call"
    watch: str = "No call"
    held_back: str = ""
    weaker_quarter: bool = False  # than the same quarter a year earlier
    areas: list = field(default_factory=list)
    notes: list = field(default_factory=list)


def _cagr(values, years):
    start, end = values[-1 - years], values[-1]
    if start is None or end is None or start <= 0 or end <= 0:
        return None
    return (end / start) ** (1 / years) - 1


def growth(company, years):
    sales = _cagr(company.annual["Sales"], years)
    profit = _cagr(company.annual["Net profit"], years)
    latest = company.annual["Net profit"][-1]
    if latest is not None and latest <= 0:
        return Area("Growth", WEAK, "latest year made a loss")
    if sales is None or latest is None:
        return Area("Growth", None, "not enough data")
    if sales < GROWTH_WEAK or (profit is not None and profit < GROWTH_WEAK):
        rating = WEAK
    elif sales >= GROWTH_STRONG and profit is not None and profit >= GROWTH_STRONG:
        rating = STRONG
    else:
        rating = OK
    profit_text = "n/a (was loss-making)" if profit is None else f"{profit:+.0%}"
    return Area("Growth", rating, f"revenue {sales:+.0%}, profit {profit_text} a year over {years}y")


def book_value(company, i):
    equity, reserves = company.annual["Equity Share Capital"][i], company.annual["Reserves"][i]
    return None if equity is None or reserves is None else equity + reserves


def _capital(company, i):
    net_worth = book_value(company, i)
    return None if net_worth is None else net_worth + (company.annual["Borrowings"][i] or 0)


def returns(company, years):
    ratios = []
    for i in range(len(company.years) - years, len(company.years)):
        profit_before_tax = company.annual["Profit before tax"][i]
        capital = (_capital(company, i - 1), _capital(company, i))
        if profit_before_tax is None or None in capital or sum(capital) <= 0:
            continue
        ebit = profit_before_tax + (company.annual["Interest"][i] or 0)
        ratios.append(ebit / (sum(capital) / 2))
    if not ratios:
        return Area("Returns", None, "not enough data")
    average = mean(ratios)
    rating = STRONG if average >= ROCE_STRONG else WEAK if average < ROCE_WEAK else OK
    return Area("Returns", rating, f"return on capital employed {average:.0%} average")


def debt(company):
    a = company.annual
    equity = book_value(company, -1)
    if equity is None:
        return Area("Debt", None, "not enough data")
    if equity <= 0:
        return Area("Debt", WEAK, "negative net worth")
    ratio = (a["Borrowings"][-1] or 0) / equity
    interest = a["Interest"][-1] or 0
    cover = ((a["Profit before tax"][-1] or 0) + interest) / interest if interest > 0 else None
    if ratio > DEBT_WEAK or (cover is not None and cover < COVER_WEAK):
        rating = WEAK
    elif ratio <= DEBT_STRONG and (cover is None or cover >= COVER_STRONG):
        rating = STRONG
    else:
        rating = OK
    cover_text = "no interest cost" if cover is None else f"interest covered {cover:.1f}x"
    return Area("Debt", rating, f"debt {ratio:.2f}x equity, {cover_text}")


def cash_quality(company, years):
    cash = company.annual["Cash from Operating Activity"][-years:]
    profit = company.annual["Net profit"][-years:]
    if None in cash or None in profit:
        return Area("Cash", None, "not enough data")
    if sum(profit) <= 0:
        return Area("Cash", None, "no profit over the period")
    ratio = sum(cash) / sum(profit)
    rating = STRONG if ratio >= CASH_STRONG else WEAK if ratio < CASH_WEAK else OK
    return Area("Cash", rating, f"operating cash is {ratio:.2f}x profit over {years}y")


def _growth_per_share(company, years):
    profit = company.annual["Net profit"]
    return _cagr([p / s if p is not None and s else None for p, s in zip(profit, company.shares)], years)


def bank_growth(company, years):
    """Growth per share, because a merger inflates a bank's total profit."""
    latest = company.annual["Net profit"][-1]
    if latest is not None and latest <= 0:
        return Area("Growth", WEAK, "latest year made a loss")
    rate_a_year = _growth_per_share(company, years)
    if rate_a_year is None:
        return Area("Growth", None, "not enough data, or a loss in the first year")
    rating = STRONG if rate_a_year >= GROWTH_STRONG else WEAK if rate_a_year < GROWTH_WEAK else OK
    return Area("Growth", rating, f"profit per share {rate_a_year:+.0%} a year over {years}y")


def bank_returns(company, years):
    """Rates the lower of the latest and average return on assets, so good past years can't hide a recent slump.

    Return on equity is only shown, because a bank can raise it by holding less capital.
    """
    profit, assets = company.annual["Net profit"], company.annual.get("Total")
    if not assets or None in (profit[-1], assets[-1], assets[-2]):
        return Area("Returns", None, "not enough data")
    ratios = [
        2 * profit[i] / (assets[i - 1] + assets[i])
        for i in range(len(assets) - years, len(assets))
        if None not in (profit[i], assets[i - 1], assets[i])
    ]
    latest, average = ratios[-1], mean(ratios)
    lower = min(latest, average)
    rating = STRONG if lower >= ROA_STRONG else WEAK if lower < ROA_WEAK else OK
    detail = f"return on assets {latest:.2%} latest, {average:.2%} average"
    net_worth = (book_value(company, -2), book_value(company, -1))
    if None not in net_worth and sum(net_worth) > 0:
        detail += f" (return on equity {2 * profit[-1] / sum(net_worth):.0%})"
    return Area("Returns", rating, detail)


def bad_loans(bank):
    rating = STRONG if bank.net_npa <= NET_NPA_STRONG else WEAK if bank.net_npa > NET_NPA_WEAK else OK
    return Area("Bad loans", rating, f"net NPA {bank.net_npa:.2f}%, gross NPA {bank.gross_npa:.2f}%")


def bank_capital(bank):
    ratio = bank.capital_ratio
    rating = STRONG if ratio >= CAPITAL_STRONG else WEAK if ratio < CAPITAL_WEAK else OK
    return Area("Capital", rating, f"total capital ratio {ratio:.1f}%")


def overall(areas):
    ratings = [area.rating for area in areas]
    if ratings.count(None) >= 2:
        return "No call"
    if ratings.count(WEAK) >= 2:
        return "Weak"
    if ratings.count(STRONG) >= 3 and WEAK not in ratings:
        return "Strong"
    return "Average"


def _compare(name, ratio, digits, history, sector):
    """(Cheap/Fair/Expensive/None, explanation, the part of its price at which an Expensive one would be Fair).

    `sector` is (index name, the same ratio).
    """
    references = []
    detail = f"{name} {ratio:.{digits}f}"
    if len(history) >= 3:
        references.append(median(history))
        detail += f" vs own 5y median {references[-1]:.{digits}f}"
    if sector:
        references.append(sector[1])
        detail += f" vs {sector[0]} {sector[1]:.{digits}f}"
    if not references:
        return None, detail + ", nothing to compare with", None
    if all(ratio > EXPENSIVE * ref for ref in references):
        return "Expensive", detail, EXPENSIVE * max(references) / ratio
    if all(ratio < CHEAP * ref for ref in references):
        return "Cheap", detail, None
    return "Fair", detail, None


def reports_quarterly(company):
    """False for most companies on NSE's SME platform. Four of their half-years would make two years look like one."""
    return all(b - a < timedelta(days=100) for a, b in pairwise(company.quarters[-4:]))


def last_four_quarters(company, name):
    """The total of that row, or None if a quarter is missing."""
    amounts = company.quarterly.get(name, [])[-4:]
    return sum(amounts) if len(amounts) == 4 and None not in amounts else None


def _pe(company):
    """(P/E on the last four quarters' profit or None, the P/E at the end of each of the last 5 years)"""
    last_four = last_four_quarters(company, "Net profit")
    if last_four is None or last_four <= 0:
        return None, []
    history = [
        price / (profit / shares)
        for price, shares, profit in zip(company.prices[-5:], company.shares[-5:], company.annual["Net profit"][-5:])
        if price and shares and profit and profit > 0
    ]
    return company.market_cap / last_four, history


def valuation(company, sector=None):
    pe, history = _pe(company)
    if pe is None:
        return None, "no profit over the last four quarters", None
    return _compare("P/E", pe, 1, history, sector)


def bank_valuation(company, sector=None):
    """Price-to-book on the latest annual balance sheet; bad-loan provisions swing a bank's P/E too much."""
    net_worth = book_value(company, -1)
    if net_worth is None or net_worth <= 0:
        return None, "no net worth to compare the price with", None
    history = []
    for i in range(-min(5, len(company.years)), 0):
        price, shares, worth = company.prices[i], company.shares[i], book_value(company, i)
        if price and shares and worth and worth > 0:
            history.append(price * shares / worth)
    return _compare("P/B", company.market_cap / net_worth, 2, history, sector)


def percent_change(before, after):
    return round(100 * (after / before - 1))


def _months(quarter_end):
    """Like "July to September 2026"."""
    return f"{quarter_end.replace(day=1) - timedelta(days=45):%B} to {quarter_end:%B %Y}"


def _profit_change(before, after, kind=""):
    """(like "profit +10%", or in words if there was a loss; whether it got worse by at least QUARTER_FALL)"""
    if before > 0 and after > 0:
        change = percent_change(before, after)
        return f"profit{kind} {change:+d}%", change <= -QUARTER_FALL
    earlier, now = (f"a {'profit' if amount > 0 else 'loss'}{kind} of ₹{abs(amount):,.{int(abs(amount) < 10)}f} crore"
                    for amount in (before, after))
    return f"{now} instead of {earlier}", after < before


def latest_quarter(company, is_bank):
    """(an Area comparing it with the same quarter a year earlier, whether it was weaker). (None, False) if it can't."""
    quarters = company.quarters
    year_ago = next((i for i, day in enumerate(quarters)
                     if (day.year + 1, day.month) == (quarters[-1].year, quarters[-1].month)), None)

    def pair(name):
        """That row's amounts a year earlier and now, or None if either is missing."""
        values = company.quarterly.get(name)
        amounts = (values[year_ago], values[-1]) if values and year_ago is not None else (None,)
        return None if None in amounts else amounts

    profit, revenue, interest = pair("Net profit"), pair("Sales"), pair("Interest")
    if not profit:
        return None, False
    if is_bank:
        revenue = revenue and interest and tuple(map(sub, revenue, interest))
    text, weaker = _profit_change(*profit)
    if revenue and min(revenue) > 0:
        text = f"{'net interest income' if is_bank else 'revenue'} {percent_change(*revenue):+d}%, {text}"
    detail = f"{_months(quarters[-1])}, compared with a year earlier: {text}"

    # A bank's other income is mostly fees, which are part of its normal business.
    total, other = pair("Profit before tax"), pair("Other Income")
    if not is_bank and total and other and abs(other[1] - other[0]) >= ONE_OFF * abs(total[0]):
        text, worse = _profit_change(*map(sub, total, other), " before tax")
        detail += f". Without other income, which can include one-offs: {text}"
        weaker = weaker or worse
    return Area("Latest quarter", None, detail), weaker


def results_due(quarter_end):
    """The deadline for a quarter's results: 45 days, or 60 for March."""
    return quarter_end + timedelta(days=60 if quarter_end.month == 3 else 45)


def latest_due_quarter(today):
    """Latest quarter end whose results deadline has passed."""
    for year in (today.year, today.year - 1):
        for month, day in ((12, 31), (9, 30), (6, 30), (3, 31)):
            end = date(year, month, day)
            if today > results_due(end):
                return end


def next_quarter(quarter_end):
    """When the quarter after it ends. 100 days later is always in the month after that."""
    return (quarter_end + timedelta(days=100)).replace(day=1) - timedelta(days=1)


def next_results(company, is_bank):
    end = next_quarter(company.quarters[-1])
    return Area("Next results", None, f"{_months(end)}, due by {results_due(end):%d %b %Y}. Get a new Screener export "
                                      f"then{', and add its new ratios' if is_bank else ''}")


def growth_needed(company, years):
    """How fast profit has to grow for the price to earn TARGET_RETURN a year, dividends included. None if unknown."""
    pe, history = _pe(company)
    if pe is None:
        return None
    end_pe = min(END_PE, median(history)) if len(history) >= 3 else END_PE
    profit = sum(filter(None, company.annual["Net profit"][-years:]))
    paid_out = sum(filter(None, company.annual.get("Dividend Amount", [])[-years:])) / profit if profit > 0 else 0
    needed = (1 + TARGET_RETURN - min(paid_out, 1) / pe) * (pe / end_pe) ** (1 / HORIZON) - 1
    grow = f"has to grow about {needed:.0%} a year for {HORIZON} years" if needed >= 0.005 else "doesn't have to grow"
    detail = f"to return {TARGET_RETURN:.0%} a year from this price, profit {grow}"
    past = _growth_per_share(company, years)
    if past is not None:
        detail += f". Profit per share {past:+.0%} a year over {years}y"
    return Area("Growth needed", None, detail)


def is_lender(company, industry):
    if industry:
        return industry == "Financial Services"
    interest = company.annual["Interest"][-1] or 0
    sales = company.annual["Sales"][-1] or 0
    return sales > 0 and interest / sales > LENDER_INTEREST_SHARE


def base_call(business, price):
    """(call if you own it, call if you're watching)."""
    if business == "Strong":
        if price in ("Cheap", "Fair"):
            return "Hold, OK to add", "Buy"
        return "Hold, don't add", "Wait"
    if business == "Average":
        return "Hold, watch", "Wait"
    if business == "Weak":
        return "Consider selling", "Avoid"
    return "No call", "No call"


def rate(company, today, industry=None, sector=None, bank=None, close=None):
    """`sector` is (index name, P/E), or P/B for a bank. `bank` is its typed BankFigures.

    `close` is the latest share price. Without it, the price is the one from the day of the export.
    """
    if bank is None and is_lender(company, industry):
        return Result("Not rated", own="Not rated", watch="Not rated",
                      notes=["If this is a bank, add its bank figures. "
                             "Other financial companies need their own rules, which aren't built yet."])
    years = min(5, len(company.years) - 1)
    if years < 3:
        return Result("No call", notes=["Fewer than 4 years of results."])
    if not reports_quarterly(company):
        return Result("No call", notes=["Its last four results aren't for four quarters in a row, so there's no call. "
                                        "Companies on NSE's SME platform only have to report every six months."])

    change = close / company.price if close and company.price else 1
    company = replace(company, market_cap=company.market_cap * change)
    if bank:
        areas = [bank_growth(company, years), bank_returns(company, years), bad_loans(bank), bank_capital(bank)]
        price, price_detail, fair_part = bank_valuation(company, sector)
    else:
        areas = [growth(company, years), returns(company, years), debt(company), cash_quality(company, years)]
        price, price_detail, fair_part = valuation(company, sector)
    needed = growth_needed(company, years)
    if not MIN_CHANGE < change < MAX_CHANGE:
        price, price_detail = None, (f"it was ₹{company.price:,.0f} in the export and is ₹{close:,.0f} now, so export "
                                     "the file again in case there was a bonus or split")
        needed = fair_part = None
    result = Result(overall(areas), price, price_detail, areas=areas,
                    fair_at=company.price * change * fair_part if company.price and fair_part else None)
    result.own, result.watch = base_call(result.business, result.price)
    if result.business == "No call":
        result.notes.append("At least two of its four areas can't be rated, so there's no call.")
    if close and not company.price:
        result.notes.append("The export has no share price, so the P/E or P/B is from the day you exported it.")

    due = latest_due_quarter(today)
    up_to_date = bool(company.quarters) and company.quarters[-1] >= due
    if not up_to_date:
        result.own = result.watch = "No call"
        result.notes.append(
            f"Its Screener export is out of date: results for the quarter to {due:%d %b %Y} should be out. "
            "Download it again.")
    if bank and not due <= bank.quarter_end < today:
        result.own = result.watch = "No call"
        result.notes.append(f"The bank figures are for the quarter to {bank.quarter_end:%d %b %Y}. "
                            f"Add the ones for the quarter to {due:%d %b %Y} or later.")

    latest, result.weaker_quarter = latest_quarter(company, bank is not None)
    upcoming = next_results(company, bank is not None) if up_to_date else None
    result.areas += [row for row in (latest, upcoming, needed) if row]
    return result


def hold_back(result, check, sharp_fall=False):
    """Lower a "Buy" after a sharp fall, or if `check` (a redflags.Check) found red flags or couldn't be completed."""
    reasons = []
    if check.flags or check.unchecked:
        reasons.append("of the red flags below" if check.flags else "the red-flag checks below aren't complete")
    if sharp_fall:
        reasons.append("of its recent sharp fall")
    if result.watch == "Buy" and reasons:
        result.held_back = (f"Lowered because {' and because '.join(reasons)}. "
                            f"On fundamentals and price alone: {result.own} / {result.watch}.")
        result.own, result.watch = "Hold, don't add", "Wait"
