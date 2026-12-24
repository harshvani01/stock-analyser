"""Red flags from the NSE filings and pledged-data files you save by hand in data/nse.

Red flags, and checks that couldn't be done, hold a positive call back. "Worth a look" items are only listed.
NSE's terms ban automated downloads, so nothing here uses the network.
"""
import csv
import html
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

LOOK_BACK = timedelta(days=365)
MAX_SILENCE = timedelta(days=60)  # companies file more often than this, so a longer gap means filings are missing
MAX_FILINGS_AGE = timedelta(days=30)
MAX_PLEDGE_AGE = timedelta(days=90)
PLEDGE_LIMIT = 25  # % of the promoters' own shares

# Red flag: filing types that are serious whatever the text says.
SERIOUS_TYPE = re.compile(
    r"resignation of statutory auditor|forensic audit|audit qualification|fraud|\bdefaults?\b|\bdelay"
    r"|one[- ]time settlement|debt restructuring|fines/penalties|revision of financial statements", re.I)
# Red flag: these words under any type, because companies often use a general one like "Updates".
SERIOUS_TEXT = re.compile(r"forensic audit|\bdefault(?:s|ed)? (?:on|in|of)\b.{0,30}payment", re.I)
NOTHING_TO_REPORT = re.compile(r"\bnil\b|\bno (?:default|delay|fraud)|\bnot (?:default|delay)", re.I)

# Red flag: a resignation by one of these, whatever type it was filed under.
LEADER = re.compile(r"\bchair|managing director|(?-i:\bMD\b)|chief executive|\bCEO\b|chief financial|\bCFO\b", re.I)
WATCHDOG = re.compile(r"(?<!non[- ])\bindependent director|statutory auditor", re.I)

# Red flag: NSE asked the company to explain a headline with one of these words. Fines, notices, recalls and court
# cases are left out because they're mostly routine.
SERIOUS_NEWS = re.compile(
    r"probe|investigat(?:e[ds]?|ing|ions?|ors?)\b|\b[ie]nquir(?:y|ies)\b|scrutin|\bexamin(?:e[ds]?|ing)\b|\bCBI\b"
    r"|\bSFIO\b|enforcement directorate|\braid|summon|arrest|fraud|scam|brib|corrupt|launder|misconduct|irregularit"
    r"|forensic|whistle|governance (?:issue|concern|lapse)|bankrupt|insolven|\bdefault|resign|\bquits?\b|\bsack|\boust"
    r"|(?<!coal[- ])(?<!gas[- ])\bfir(?:ing|ed|es)\b|\bstep(?:s|ped|ping)? down\b(?! subsidiar)", re.I)

# Worth a look: types whose text rarely says what happened, and words in any other filing.
VAGUE_TYPE = re.compile(
    r"orders passed|litigation|change in auditors|insolvency|key licenses|disclosure of material issue"
    r"|credit rating ?- ?revision", re.I)
REVIEW_WORDS = re.compile(
    r"law firm|legal review|internal (?:review|investigation|enquiry|inquiry)|forensic|whistle|search and seizure", re.I)

FILING_COLUMNS = {"SYMBOL", "COMPANY NAME", "SUBJECT", "DETAILS", "BROADCAST DATE/TIME", "ATTACHMENT"}
PLEDGED = "PROMOTER SHARES ENCUMBERED AS OF LAST QUARTER % OF PROMOTER SHARES (X/A)"
PLEDGE_COLUMNS = {"NAME OF COMPANY", "TOTAL PROMOTER HOLDING NO. OF SHARES (A)", PLEDGED, "BROADCAST DATE"}


@dataclass(frozen=True, order=True)
class Filing:
    when: datetime  # first, so filings sort by time
    symbol: str
    company: str
    type: str
    text: str
    link: str

    @property
    def unnamed(self):
        """NSE's summary only repeats the filing type."""
        return self.text.lower() == self.type.lower()


@dataclass
class Item:
    text: str
    link: str = ""


@dataclass
class Check:
    flags: list = field(default_factory=list)
    look: list = field(default_factory=list)
    checked: list = field(default_factory=list)
    unchecked: list = field(default_factory=list)


def _rows(path):
    """(column names, rows), with stray spaces and line breaks removed."""
    with path.open(encoding="utf-8-sig", errors="replace", newline="") as f:
        reader = csv.DictReader(f)
        rows = [{" ".join(k.split()): (v or "").strip() for k, v in row.items() if k} for row in reader]
        return {" ".join(name.split()) for name in reader.fieldnames or ()}, rows


def _time(text):
    try:
        return datetime.strptime(text, "%d-%b-%Y %H:%M:%S")
    except ValueError:
        raise ValueError(f"date '{text}' should look like 01-Oct-2026 18:23:52; "
                         "download it again and don't save it from Excel") from None


def _filing(row):
    text = " ".join(html.unescape(row["DETAILS"]).split())
    if row["SUBJECT"].lower() == "news verification":
        headline = re.search(r"captioned\s*(.+?)[\s.]*(?:The response|The Company's|$)", text)
        text = headline[1] if headline else text
    else:
        text = re.sub(r"^.{0,150}?\binformed(?: the Exchange)?(?: about| regarding| that)?\s*", "", text)
    text = text.strip("\"'. ")
    link = row["ATTACHMENT"] if row["ATTACHMENT"].startswith("http") else ""
    return Filing(_time(row["BROADCAST DATE/TIME"]), row["SYMBOL"].upper(), row["COMPANY NAME"],
                  " ".join(row["SUBJECT"].split()), text, link)


def _name_key(name):
    words = re.sub(r"[^a-z0-9]+", " ", name.lower().replace("&", " and ")).split()
    return " ".join("limited" if word == "ltd" else word for word in words)


def _pledges(rows):
    """{company name key: (date, % of promoters' shares tied up, or None if NSE left it blank)}"""
    pledges = {}
    for row in rows:
        no_promoters = row["TOTAL PROMOTER HOLDING NO. OF SHARES (A)"] == "0"
        percent = 0.0 if no_promoters else float(row[PLEDGED]) if row[PLEDGED] else None
        pledges[_name_key(row["NAME OF COMPANY"])] = _time(row["BROADCAST DATE"]).date(), percent
    return pledges


def read_file(path):
    """(filings, pledges) from one file. NSE's file names vary, so it's recognised by its columns."""
    columns, rows = _rows(path)
    if FILING_COLUMNS <= columns:
        return {_filing(row) for row in rows}, {}
    if PLEDGE_COLUMNS <= columns:
        return set(), _pledges(rows)
    raise ValueError("it isn't one of the NSE files listed in the README")


def read_saved(folder):
    """(filings, pledges, problems). A file that can't be read is skipped, which leaves its companies unchecked."""
    filings, pledges, problems = set(), {}, []
    for path in sorted(folder.glob("*.csv")):
        if path.name.startswith("ind_"):  # market.py reads these
            continue
        try:
            more_filings, more_pledges = read_file(path)
        except (OSError, ValueError, csv.Error) as error:
            problems.append(f"Skipped {path.name}: {error}.")
            continue
        filings |= more_filings
        for key, entry in more_pledges.items():
            pledges[key] = max(entry, pledges.get(key, entry), key=lambda e: e[0])
    return filings, pledges, problems


def _level(filing, is_bank):
    """Returns "flag", "look", "vague" (listed as a count) or None."""
    about = f"{filing.type} {re.sub(r' ?- ?', '-', filing.text)}"
    kind = filing.type.lower()
    if SERIOUS_TYPE.search(kind) or SERIOUS_TEXT.search(filing.text):
        # A bank's fraud filings are mostly about borrowers who cheated it.
        routine = NOTHING_TO_REPORT.search(filing.text) or is_bank and "fraud" in kind
        return "look" if routine else "flag"
    if kind == "news verification":
        return "flag" if SERIOUS_NEWS.search(filing.text) else None
    if "resign" in about.lower() and (LEADER.search(about) or WATCHDOG.search(about)):
        return "flag"
    if "resign" in kind:
        return None if " as " in filing.text else "look"  # no "as Company Secretary" or similar, so the role is unknown
    if any(word in kind for word in ("cessation", "retire", "change in management")):
        return "look" if LEADER.search(about) else None
    if VAGUE_TYPE.search(kind):
        return "vague"
    return "look" if REVIEW_WORDS.search(filing.text) else None


def _describe(filing):
    text = filing.text if len(filing.text) <= 200 else filing.text[:197] + "..."
    if filing.type.lower() == "news verification":
        text = f'NSE asked about the news report "{text}"'
    elif filing.unnamed and filing.type.lower() == "resignation of director/kmp/smp":
        text = ("A director or senior manager resigned, but the summary doesn't say who. "
                "The chair, CEO, CFO or an independent director would be a red flag")
    elif not filing.unnamed and SERIOUS_TYPE.search(filing.type):
        text = f"{filing.type}: {text}"
    return Item(f"{filing.when:%d %b %Y}: {text}", filing.link)


def _repeats(unnamed, named):
    """A resignation is often filed twice, once with the name and once without. Could these two be the same one?"""
    if "resign" not in unnamed.type.lower() or abs(unnamed.when - named.when) > timedelta(days=1):
        return False
    kind, text = unnamed.type.lower(), named.text.lower()
    if "auditor" in kind or "auditor" in text:
        return "auditor" in kind and "auditor" in text
    return "independent" not in kind or "independent" in text or "chair" in text


def _check_filings(filings, is_bank, result):
    """`filings` are one company's, newest first."""
    levels = [(f, _level(f, is_bank)) for f in filings]
    named = [f for f, level in levels if level == "flag" and "resign" in f.text.lower() and not f.unnamed]
    seen, vague = set(), {}
    for filing, level in levels:
        if level == "vague":
            vague.setdefault(filing.type, []).append(filing)
            continue
        # NSE's question about a headline and the company's reply have the same text, so keep only the newer one.
        # Filings that just repeat their type are told apart by their links.
        key = filing.type, filing.link if filing.unnamed else filing.text.lower()
        if level is None or key in seen or filing.unnamed and any(_repeats(filing, other) for other in named):
            continue
        seen.add(key)
        (result.flags if level == "flag" else result.look).append(_describe(filing))
    for kind, group in vague.items():
        count = "1 filing" if len(group) == 1 else f"{len(group)} filings, latest"
        result.look.append(Item(f"{kind}: {count} on {group[0].when:%d %b %Y}", group[0].link))


def _missing_stretches(days, today):
    """Parts of the last year with no filings for so long that the saved files must be incomplete."""
    start = today - LOOK_BACK
    before = [day for day in days if day <= start]
    points = [max(before, default=start), *sorted({day for day in days if start < day < today}), today]
    if today in days:
        points.append(today)
    stretches = []
    for i, (left, right) in enumerate(zip(points, points[1:])):
        limit = MAX_FILINGS_AGE if i == len(points) - 2 else MAX_SILENCE
        if right - left > limit:
            stretches.append((max(left, start), right))
    return stretches


def _check_pledge(names, pledges, today, result):
    if not pledges:
        result.unchecked.append("Pledged shares: no NSE pledged-data file saved.")
        return
    day, percent = next((pledges[key] for key in map(_name_key, names) if key in pledges), (None, None))
    if percent is None:
        result.unchecked.append("Pledged shares: NSE's file has no figure for this company. "
                                "Look up its \"Pledged percentage\" on Screener.")
    elif today - day > MAX_PLEDGE_AGE:
        result.unchecked.append(f"Pledged shares: the saved file is from {day:%d %b %Y}. Save a newer one.")
    else:
        text = f"{round(percent, 1):g}% of promoters' shares are pledged or otherwise tied up ({day:%d %b %Y})"
        if percent > PLEDGE_LIMIT:
            result.flags.append(Item(text))
        else:
            result.checked.append(text)


def check(symbol, name, filings, pledges, today, is_bank=False):
    """`filings` and `pledges` come from read_saved. `name` is Screener's, for finding the company's pledge figure."""
    result = Check()
    own = sorted((f for f in filings if f.symbol == symbol and f.when.date() <= today), reverse=True)
    recent = [f for f in own if f.when.date() >= today - LOOK_BACK]
    if recent:
        _check_filings(recent, is_bank, result)
        result.checked.append(f"{len(recent)} filings read, {recent[-1].when:%d %b %Y} to {recent[0].when:%d %b %Y}")
        for left, right in _missing_stretches([f.when.date() for f in own], today):
            result.unchecked.append(f"Filings from {left:%d %b %Y} to {right:%d %b %Y}: none in the saved files.")
    else:
        result.unchecked.append(f"Filings: none saved for {symbol} from the last 12 months.")
    _check_pledge([name, *(f.company for f in own)], pledges, today, result)
    return result
