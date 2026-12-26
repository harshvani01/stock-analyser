"""The yearly figures a stock's page draws as charts. They only add information and never change the call."""
from .scorecard import MAX_CHANGE, MIN_CHANGE, book_value, last_four_quarters, reports_quarterly

YEARS = 10


def yearly(company, is_bank, close=None):
    """(labels like "Mar 2026", oldest first, [[title, unit, an amount or None for each label], ...])

    The last label is "Latest", for the last four quarters or the latest price. `close` is that price, if it's known.
    A bank's figures are per share, because a merger inflates its totals.
    """
    price = close or company.price
    if close and company.price and not MIN_CHANGE < close / company.price < MAX_CHANGE:
        price = None  # there may have been a bonus or a split, and the earlier prices don't allow for it
    if is_bank:
        shares = [*company.shares, company.price and company.market_cap / company.price]
        worth = [*(book_value(company, i) for i in range(len(company.years))), None]
        figures = [("Profit per share", "", _divide(_with_latest(company, "Net profit"), shares)),
                   ("Book value per share", "", _divide(worth, shares))]
    else:
        figures = [("Revenue", "crore", _with_latest(company, "Sales")),
                   ("Profit", "crore", _with_latest(company, "Net profit"))]
    figures.append(("Share price", "", [*company.prices, price]))
    labels = [*(f"{day:%b %Y}" for day in company.years), "Latest"]
    return labels[-YEARS - 1:], [
        [title, unit, [None if amount is None else round(amount, 2) for amount in amounts[-YEARS - 1:]]]
        for title, unit, amounts in figures if len(amounts) - amounts.count(None) > 1]


def _with_latest(company, name):
    current = (company.years and company.quarters and company.quarters[-1] >= company.years[-1]
               and reports_quarterly(company))
    return [*company.annual[name], last_four_quarters(company, name) if current else None]


def _divide(amounts, shares):
    return [amount / count if amount is not None and count else None for amount, count in zip(amounts, shares)]
