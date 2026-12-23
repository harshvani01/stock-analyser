"""Fundamentals scorecard and base call. Tune the cut-offs below."""
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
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
    own: str = "No call"
    watch: str = "No call"
    held_back: str = ""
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


def _net_worth(company, i):
    equity, reserves = company.annual["Equity Share Capital"][i], company.annual["Reserves"][i]
    return None if equity is None or reserves is None else equity + reserves


def _capital(company, i):
    net_worth = _net_worth(company, i)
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
    equity = _net_worth(company, -1)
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


def bank_growth(company, years):
    """Growth per share, because a merger inflates a bank's total profit."""
    profit = company.annual["Net profit"]
    if profit[-1] is not None and profit[-1] <= 0:
        return Area("Growth", WEAK, "latest year made a loss")
    per_share = [p / s if p is not None and s else None for p, s in zip(profit, company.shares)]
    rate_a_year = _cagr(per_share, years)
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
    net_worth = (_net_worth(company, -2), _net_worth(company, -1))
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
    """(Cheap/Fair/Expensive/None, explanation). `sector` is (index name, the same ratio)."""
    references = []
    detail = f"{name} {ratio:.{digits}f}"
    if len(history) >= 3:
        references.append(median(history))
        detail += f" vs own 5y median {references[-1]:.{digits}f}"
    if sector:
        references.append(sector[1])
        detail += f" vs {sector[0]} {sector[1]:.{digits}f}"
    if not references:
        return None, detail + ", nothing to compare with"
    if all(ratio > EXPENSIVE * ref for ref in references):
        return "Expensive", detail
    if all(ratio < CHEAP * ref for ref in references):
        return "Cheap", detail
    return "Fair", detail


def valuation(company, sector=None):
    last_four = company.quarterly["Net profit"][-4:]
    if len(last_four) < 4 or None in last_four or sum(last_four) <= 0:
        return None, "no profit over the last four quarters"
    pe = company.market_cap / sum(last_four)

    history = [
        price / (profit / shares)
        for price, shares, profit in zip(company.prices[-5:], company.shares[-5:], company.annual["Net profit"][-5:])
        if price and shares and profit and profit > 0
    ]
    return _compare("P/E", pe, 1, history, sector)


def bank_valuation(company, sector=None):
    """Price-to-book on the latest annual balance sheet; bad-loan provisions swing a bank's P/E too much."""
    net_worth = _net_worth(company, -1)
    if net_worth is None or net_worth <= 0:
        return None, "no net worth to compare the price with"
    history = []
    for i in range(-min(5, len(company.years)), 0):
        price, shares, worth = company.prices[i], company.shares[i], _net_worth(company, i)
        if price and shares and worth and worth > 0:
            history.append(price * shares / worth)
    return _compare("P/B", company.market_cap / net_worth, 2, history, sector)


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
                      notes=["If this is a bank, add its figures to data\\banks.csv (see README). "
                             "Other financial companies need their own rules (not built yet)."])
    years = min(5, len(company.years) - 1)
    if years < 3:
        return Result("No call", notes=["Fewer than 4 years of results."])

    change = close / company.price if close and company.price else 1
    company = replace(company, market_cap=company.market_cap * change)
    if bank:
        areas = [bank_growth(company, years), bank_returns(company, years), bad_loans(bank), bank_capital(bank)]
        price, price_detail = bank_valuation(company, sector)
    else:
        areas = [growth(company, years), returns(company, years), debt(company), cash_quality(company, years)]
        price, price_detail = valuation(company, sector)
    if not MIN_CHANGE < change < MAX_CHANGE:
        price, price_detail = None, (f"it was ₹{company.price:,.0f} in the export and is ₹{close:,.0f} now, so export "
                                     "the file again in case there was a bonus or split")
    result = Result(overall(areas), price, price_detail, areas=areas)
    result.own, result.watch = base_call(result.business, result.price)
    if close and not company.price:
        result.notes.append("The export has no share price, so the P/E or P/B is from the day you exported it.")

    due = latest_due_quarter(today)
    if not company.quarters or company.quarters[-1] < due:
        result.own = result.watch = "No call"
        result.notes.append(
            f"File is out of date: results for the quarter to {due:%d %b %Y} should be out. Download it again.")
    if bank and not due <= bank.quarter_end < today:
        result.own = result.watch = "No call"
        result.notes.append(f"data\\banks.csv has the quarter to {bank.quarter_end:%d %b %Y}; "
                            f"it needs the quarter to {due:%d %b %Y} or later.")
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
