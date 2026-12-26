"""Finds the company you mean from its name or NSE symbol, even if it's misspelled.

The list is made from FinanceDatabase, whose licence is in companies-licence.txt. A copy comes with this program, and a
newer one is downloaded to the data folder every week. Only `_fetch` uses the network.

To renew the copy that comes with the program: python -m analyser.companies
"""
import csv
import io
import re
from collections import defaultdict
from datetime import date, timedelta
from difflib import SequenceMatcher, get_close_matches
from http.client import HTTPException
from pathlib import Path
from typing import NamedTuple
from urllib.request import Request, urlopen

from .files import save
from .names import ALIASES

SHIPPED = Path(__file__).with_name("companies.csv")
SOURCE = "https://raw.githubusercontent.com/JerBouma/FinanceDatabase/main/database/equities/{}.csv"
MAX_AGE = timedelta(days=7)
FEWEST = 2000  # if there are fewer companies, something is wrong with the download
ORDINARY_SHARE = re.compile(r"INE.{4}01.{3}")  # an ISIN like this. Funds, trusts and rights have others
SIZES = ("Mega Cap", "Large Cap", "Mid Cap", "Small Cap", "Micro Cap", "Nano Cap")
LARGEST = SIZES[:2]
ERRORS = (OSError, HTTPException, LookupError, ValueError, csv.Error)

# Companies the source still has under an old name -> the name in NSE's Nifty 500 list.
RENAMED = {
    "Affle (India) Limited": "Affle 3i Limited",
    "Escorts Limited": "Escorts Kubota Limited",
    "Gallantt Metal Limited": "Gallantt Ispat Limited",
    "Jindal Steel & Power Limited": "Jindal Steel Limited",
    "Macrotech Developers Limited": "Lodha Developers Limited",
    "Redington (India) Limited": "Redington Limited",
    "Sagility India Limited": "Sagility Limited",
}

IGNORED = {"and", "limited", "ltd", "of", "the"}
SHORT = {"co": "company", "corp": "corporation", "corpn": "corporation", "inds": "industries"}
# How well a company fits what was typed: it's the whole name, the start of it, or the same letters without the spaces.
# From 1 down, it has all or most of the words, or similar ones. LEAST has the first word right, but not the rest.
WHOLE, START, LETTERS, LEAST = 3, 2, 1.5, 0.6
SURE = 0.9  # enough if nothing else is similar


class Company(NamedTuple):
    symbol: str
    name: str
    former: tuple = ()  # old symbols and names
    isin: str = ""
    sector: str = ""  # only the largest companies have one
    financial: str = ""  # "yes" for a bank, another lender, an insurer, a broker, a fund house and so on


def read(folder):
    """Every company in the newest list, larger ones first."""
    return _newest(folder)[1]


def _newest(folder):
    """(the day the list was made, [Company])"""
    shipped = _load(SHIPPED)
    try:
        return max(shipped, _load(folder / SHIPPED.name))
    except ERRORS:  # there may be no newer one yet
        return shipped


def _load(path):
    with path.open(encoding="utf-8", newline="") as f:
        day = date.fromisoformat(next(f, "").split()[-1])
        return day, [Company(row["symbol"], row["name"], tuple(filter(None, row["former"].split("; "))), row["isin"],
                             row["sector"], row["financial"]) for row in csv.DictReader(f, restval="")]


def update(folder, today):
    """Renews the list once a week. The old one is good enough if that fails, so the page doesn't mention it."""
    day = _newest(folder)[0]
    if today - day < MAX_AGE:
        return
    print("Getting the list of companies...", flush=True)
    try:
        _renew(folder / SHIPPED.name, today)
    except ERRORS as error:
        print(f"Couldn't get it ({error}), so the one from {day:%d %b %Y} stays in use.", flush=True)


def _renew(path, today):
    listed = parse([_fetch(SOURCE.format(exchange)) for exchange in ("NSE", "NSI")])  # its companies are in both
    if len(listed) < FEWEST:
        raise ValueError(f"it has only {len(listed)} companies")
    text = io.StringIO()
    text.write(f"# From https://github.com/JerBouma/FinanceDatabase on {today}\r\n")
    rows = [company._replace(former="; ".join(company.former)) for company in listed]
    csv.writer(text).writerows([Company._fields, *rows])
    save(path, text.getvalue())


def _fetch(url):
    with urlopen(Request(url, headers={"User-Agent": "stock-analyser (personal use)"}), timeout=10) as reply:
        return reply.read()


def parse(files):
    """[Company] from FinanceDatabase's files. Among those of the same size, short names come first."""
    rows = [row for file in files for row in csv.DictReader(io.StringIO(file.decode("utf-8"), newline=""), restval="")]
    for row in rows:
        row["symbol"] = row["symbol"].removesuffix(".NS")
    listed = [row for row in rows if row["delisted"] == "False" and ORDINARY_SHARE.fullmatch(row["isin"])]
    listed.sort(key=lambda row: (SIZES.index(row["market_cap"]) if row["market_cap"] in SIZES else len(SIZES),
                                 len(row["name"]), row["symbol"]))

    # When a company changes its symbol, the old one stays in the list as delisted.
    same_share, same_name, former = {row["isin"]: row for row in listed}, defaultdict(list), defaultdict(list)
    for row in listed:
        same_name[" ".join(_words(row["name"]))].append(row)
    for old in rows:
        if old["delisted"] == "True":
            matches = same_name[" ".join(_words(old["name"]))]
            now = same_share.get(old["isin"]) or (matches[0] if len(matches) == 1 else None)
            if now:
                symbol = old["symbol"].split("-")[0]  # what's after it is only the kind of share
                former[now["symbol"]] += [symbol] * (symbol != now["symbol"].split("-")[0])
                former[now["symbol"]] += [old["name"]] * (_words(old["name"]) != _words(now["name"]))
    for row in listed:
        if row["name"] in RENAMED:
            former[row["symbol"]].append(row["name"])
    return [Company(row["symbol"], RENAMED.get(row["name"], row["name"]), tuple(dict.fromkeys(former[row["symbol"]])),
                    row["isin"], _sector(row), "yes" if row["sector"] == "Financials" else "") for row in listed]


def _sector(row):
    """Banks are on their own, because no other lender can be rated yet."""
    if row["market_cap"] not in LARGEST:
        return ""
    return "Banks" if row["industry"] == "Banks" else row["sector"]


def _words(text):
    """["hdfc", "bank"] for "The HDFC Bank Ltd."."""
    text = re.sub("['\u2019]", "", text.lower()).replace("&", " and ")
    return [word for word in re.findall(r"[^\W_]+", text) if word not in IGNORED]


def label(company):
    """How the page's suggestions name it. `choose` recognises that."""
    return f"{company.name} ({company.symbol})"


def named(name, listed):
    """The Company with exactly this name, now or in the past. None if there isn't one, or more than one.

    It's for names in files, where nobody checks the choice, so being like it isn't enough: ISF isn't IntraSoft (ISFT).
    """
    wanted = _spelled(name)
    for names in (lambda company: [company.name], lambda company: [company.symbol, *ALIASES.get(company.symbol, ())],
                  lambda company: company.former):
        found = [company for company in listed if wanted in map(_spelled, names(company))]
        if found:
            return found[0] if len(found) == 1 else None
    return None


def with_isin(isin, listed):
    """The Company whose shares have this ISIN, or had it before a split. None if there isn't one, or more than one."""
    for length in (12, 7):  # the first 7 characters stay the same in a split
        found = [company for company in listed if company.isin[:length] == isin[:length]]
        if found:
            return found[0] if len(found) == 1 else None
    return None


def _spelled(name):
    """The same for "Oil & Natural Gas Corpn Ltd" and "Oil and Natural Gas Corporation Limited"."""
    return "".join(SHORT.get(word, word) for word in _words(name))


def choose(text, listed):
    """The one Company that `text` clearly means, or None if the user should have a look."""
    symbol = re.search(r"\(([^()]+)\)$", text)
    for company in listed if symbol else ():
        if company.symbol == symbol[1]:
            return company
    found = search(text, listed)
    best, second = [*(score for score, _ in found), 0, 0][:2]
    sure = best == WHOLE and second < START or best >= SURE and not second
    return found[0][1] if sure and (best > 1 or _begins(found[0][1], text)) else None


def _begins(company, text):
    """Whether one of its names begins like `text`. Air India isn't Tenneco Clean Air India."""
    firsts = {words[0] for words in _names(company)}
    return not firsts.isdisjoint(_likeness(_words(text)[0], firsts))


def _names(company):
    """The words of each name it has now."""
    names = company.name, company.symbol, *ALIASES.get(company.symbol, ())
    return [words for name in names if (words := _words(name))]


def search(text, listed):
    """[(score, Company)] for those that could be meant, the best first. If two are equal, that's the larger one."""
    typed = _words(text[:100])
    if not typed:
        return []
    names = [_names(company) for company in listed]
    former = [[_words(name) for name in company.former] for company in listed]
    known = {word for group in names + former for words in group for word in words}
    likeness = [_likeness(word, known) for word in typed]

    def fit(words):
        spelled, wanted = "".join(words), "".join(typed)
        if spelled == wanted:
            return WHOLE
        if words[:len(typed)] == typed:
            return START
        if spelled.startswith(wanted):
            return LETTERS
        return LEAST if len(typed[0]) > 2 and spelled.startswith(typed[0]) else 0

    def share(group):  # of all its names together, so that "SBI Bank" finds State Bank of India
        words = {word for name in group for word in name}
        return sum(max((alike.get(word, 0) for word in words), default=0) for alike in likeness) / len(typed)

    # An old name is never as good as a current one, which can be another company's. LAL was Lorenzini Apparels.
    # Only some of its words aren't enough to be sure: Jindal Steel was Jindal Steel & Power, not Jindal Power.
    scores = [max(*map(fit, now), *(min(fit(words), START) for words in before), share(now),
                  min(share(now + before), SURE - 0.01)) for now, before in zip(names, former)]
    best = max(scores)
    least = max(1, best / 2) if best >= 1 else max(LEAST, best - 0.15)
    found = [(score, company) for score, company in zip(scores, listed) if score >= least]
    return sorted(found, key=lambda match: match[0], reverse=True)


def _likeness(typed, known):
    """{word: how much it's like the typed one}, without those that are too different."""
    alike = {word: SequenceMatcher(None, word, typed).ratio()
             for word in get_close_matches(typed, known, len(known), 0.7)}
    if len(typed) > 2:
        alike |= {word: 0.9 for word in known if word.startswith(typed)}
    return alike | {typed: 1}


if __name__ == "__main__":
    _renew(SHIPPED, date.today())
