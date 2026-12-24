"""RBI press releases, SEBI orders and BusinessLine headlines, saved in data/news. Only `_fetch` uses the network.

An RBI or SEBI title that names the company can be a red flag. Headlines never change the call, because their words
can't tell whether the company did something wrong, was the victim, or was only warning about it.
"""
import html
import json
import re
import statistics
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from http.client import HTTPException
from typing import NamedTuple
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from . import names
from .files import save
from .redflags import LOOK_BACK, SERIOUS_NEWS, Item

KEEP = {"RBI": LOOK_BACK, "SEBI": LOOK_BACK, "BusinessLine": timedelta(days=30)}
REFRESH = 60 * 60  # seconds before asking a source again; BusinessLine wants at least an hour
MAX_HEADLINES = 8
# A headline with one of these, or one of redflags.SERIOUS_NEWS, may be serious, so it's listed first.
SERIOUS_HEADLINE = re.compile(
    SERIOUS_NEWS.pattern + r"|siphon|heist|cyber ?attack|import alert|(?:warning|action|response) letter", re.I)

# Red flag: an RBI or SEBI title with the company's full name and one of these, unless it's about easing the step.
SERIOUS_STEP = re.compile(
    r"\baction against|\b35 ?A\b|\b45 ?L\b|supersed|supersession|moratorium|\bcancel|winding up|interim order"
    r"|confirmatory order|restrain|debar", re.I)
EASED = re.compile(r"\bremov|relax|\brevo[ck]|withdraw|\blift|vacat", re.I)
LIFTED = re.compile(r"\bremoval of supervisory restrictions", re.I)  # so RBI's earlier steps are only worth a look

RBI_PAGE = "https://www.rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx"
RBI_FORM = re.compile(r'<input type="hidden" name="([^"]+)"[^>]*?value="([^"]*)"')
RBI_ENTRY = re.compile(r'class="tableheader"[^>]*><b>([A-Z][a-z]{2} \d{1,2}, \d{4})'
                       r"|href=BS_PressReleaseDisplay\.aspx\?prid=(\d+)>(.*?)</a>", re.S)
SEBI_FEED = "https://www.sebi.gov.in/sebirss.xml"
BUSINESSLINE = "https://www.thehindubusinessline.com/{}/feeder/default.rss"
SECTIONS = ("companies", "markets/stock-markets", "money-and-banking", "info-tech")
# BusinessLine numbers its stories, about 4,000 a day, so one this far behind the rest is old, whatever its date says.
OLD_STORY = 100_000

DAY = timedelta(days=1)
ERRORS = (OSError, HTTPException, ET.ParseError, AttributeError, LookupError, TypeError, ValueError)


class Story(NamedTuple):
    day: date
    title: str
    link: str


@dataclass
class Saved:
    """What's saved from one source, up to KEEP days old."""
    stories: list = field(default_factory=list)  # newest first
    periods: list = field(default_factory=list)  # (first day, last day) of each stretch with nothing missing


@dataclass
class News:
    serious: list = field(default_factory=list)  # Items: headlines that may be serious
    other: list = field(default_factory=list)
    more: int = 0  # how many weren't listed
    covered: str = ""
    further: list = field(default_factory=list)  # Items: links to look it up elsewhere by hand


def _load(folder, source, today):
    start = today - KEEP[source]
    try:
        saved = json.loads((folder / f"{source}.json").read_text(encoding="utf-8"))
        stories = [Story(date.fromisoformat(day), title, link) for day, title, link in saved["stories"]]
        periods = [(date.fromisoformat(first), date.fromisoformat(last)) for first, last in saved["periods"]]
    except ERRORS:
        return Saved()
    return Saved(sorted((story for story in stories if story.day >= start), reverse=True),
                 [(max(first, start), last) for first, last in periods if last >= start])


def read_saved(folder, today):
    """{source: Saved}"""
    return {source: _load(folder, source, today) for source in KEEP}


def _add(saved, stories, period):
    """`period` is the stretch that `stories` cover, or None if some may be missing."""
    by_link = {story.link: story for story in [*saved.stories, *stories]}
    periods = []
    for first, last in sorted([*saved.periods, *([period] if period and period[0] <= period[1] else [])]):
        if periods and first <= periods[-1][1]:
            periods[-1] = periods[-1][0], max(last, periods[-1][1])
        else:
            periods.append((first, last))
    return Saved(sorted(by_link.values(), reverse=True), periods)


def _covers(saved, first, last):
    return any(start <= first and last <= end for start, end in saved.periods)


def _fetch(url, form=None):
    """Tries three times, because SEBI's site often doesn't answer."""
    data = urlencode(form).encode() if form else None
    for tries_left in (2, 1, 0):
        try:
            with urlopen(Request(url, data, {"User-Agent": "stock-analyser (personal use)"}), timeout=30) as reply:
                return reply.read()
        except (OSError, HTTPException) as error:
            if isinstance(error, HTTPError) or not tries_left:  # an HTTPError is an answer, so don't ask again
                raise
            time.sleep(3)


def parse_rbi(data, year):
    stories, day = [], None
    for found in RBI_ENTRY.finditer(data.decode("utf-8-sig", "replace")):
        if found[1]:
            day = datetime.strptime(found[1], "%b %d, %Y").date()
        else:
            title = html.unescape(re.sub(r"<[^>]+>", " ", found[3]))
            stories.append(Story(day, " ".join(title.split()), f"{RBI_PAGE}?prid={found[2]}"))
    if not stories or min(stories).day > date(year, 1, 7):
        raise ValueError(f"its list for {year} isn't complete")
    return stories


def parse_feed(data):
    """An RSS feed's stories. SEBI writes dates like "23 Dec, 2026 +0530"."""
    stories = []
    for item in ET.fromstring(data.strip()).iter("item"):
        day = re.search(r"(\d{1,2} [A-Z][a-z]{2}),? (\d{4})", item.findtext("pubDate"))
        stories.append(Story(datetime.strptime(f"{day[1]} {day[2]}", "%d %b %Y").date(),
                             " ".join(html.unescape(item.findtext("title")).split()), item.findtext("link").strip()))
    if not stories:
        raise ValueError("its feed is empty")
    return stories


def drop_old(stories):
    """BusinessLine gives some old stories a new date."""
    numbers = {story: int(found[1]) for story in stories if (found := re.search(r"article(\d+)\.ece", story.link))}
    oldest = statistics.median(numbers.values()) - OLD_STORY if numbers else 0
    return [story for story in stories if numbers.get(story, oldest) >= oldest]


# Each of these yields (stories, the period they cover).

def _rbi(saved, today):
    """RBI lists a whole year at a time. Last year's list is only needed once."""
    form = {}
    for year in range((today - LOOK_BACK).year, today.year + 1):
        first, last = date(year, 1, 1), min(today, date(year + 1, 1, 1))
        if year == today.year or not _covers(saved, max(first, today - LOOK_BACK), last):
            form = form or dict(RBI_FORM.findall(_fetch(RBI_PAGE).decode("utf-8-sig", "replace")))
            page = _fetch(RBI_PAGE, {**form, "hdnYear": year, "hdnMonth": 0,
                                     "UsrFontCntr$txtSearch": "", "UsrFontCntr$btn": ""})
            yield parse_rbi(page, year), (first, last)


def _sebi(saved, today):
    stories = parse_feed(_fetch(SEBI_FEED))
    yield stories, (min(stories).day + DAY, today)  # the oldest day in a feed may be cut off


def _businessline(saved, today):
    first = date.min
    for section in SECTIONS:
        stories = drop_old(parse_feed(_fetch(BUSINESSLINE.format(section))))
        first = max(first, min(stories).day + DAY)
        yield stories, None
    yield [], (first, today)


def update(folder, today):
    """Download whatever is over an hour old. Returns a line for each problem; older news stays in use."""
    folder.mkdir(exist_ok=True)
    problems = []
    for source, download in (("RBI", _rbi), ("SEBI", _sebi), ("BusinessLine", _businessline)):
        saved = _load(folder, source, today)
        complete = _covers(saved, today - LOOK_BACK if source == "RBI" else today, today)
        if complete and time.time() - (folder / f"{source}.json").stat().st_mtime < REFRESH:
            continue
        print(f"Getting news from {source}...", flush=True)
        try:
            for stories, period in download(saved, today):
                saved = _add(saved, stories, period)
                save(folder / f"{source}.json", json.dumps(vars(saved), default=str, ensure_ascii=False, indent=0))
        except ERRORS as error:
            problems.append(f"Couldn't get all the latest news from {source} ({error}).")
    return problems


def _covered(what, saved, start):
    if not saved.periods:
        return f"{what}: none saved, so they weren't checked"
    first, last = saved.periods[-1]
    text = f"{what} from {first:%d %b %Y} to {last:%d %b %Y}"
    return text if first <= start else f"{text}, and only some from before that"


def check_regulators(check, symbol, name, saved, today):
    """Adds what RBI and SEBI said about the company to `check`, a redflags.Check. `saved` comes from read_saved."""
    for source, what in (("RBI", "RBI press releases"), ("SEBI", "SEBI orders")):
        lifted = False
        for story in saved[source].stories:
            text = f"{story.day:%d %b %Y}, {source}: {story.title}"
            if names.in_official_title(story.title, name):
                serious = SERIOUS_STEP.search(story.title) and not EASED.search(story.title) and not lifted
                (check.flags if serious else check.look).append(Item(text, story.link))
                lifted = lifted or LIFTED.search(story.title)
            elif names.in_headline(story.title, symbol, name):
                check.look.append(Item(f"{text} (a similar name, maybe a group company)", story.link))
        check.checked.append(_covered(what, saved[source], today - KEEP[source]))


def find(symbol, name, saved, today):
    """Headlines about the company from the last 30 days, the ones that may be serious first."""
    paper = saved["BusinessLine"]
    stories = [story for story in paper.stories if names.in_headline(story.title, symbol, name)]
    stories.sort(key=lambda story: not SERIOUS_HEADLINE.search(story.title))
    news = News(more=max(0, len(stories) - MAX_HEADLINES))
    for story in stories[:MAX_HEADLINES]:
        group = news.serious if SERIOUS_HEADLINE.search(story.title) else news.other
        group.append(Item(f"{story.day:%d %b %Y}: {story.title}", story.link))
    news.covered = _covered("BusinessLine headlines", paper, today - KEEP["BusinessLine"])
    news.further = _further(symbol, name)
    return news


def _further(symbol, name):
    """Sites that don't let programs read them, or only for money. You can still open them yourself."""
    query = " OR ".join(f'"{term}"' for term in names.search_terms(symbol, name))
    google = "https://news.google.com/search?" + urlencode({"q": query, "hl": "en-IN", "gl": "IN", "ceid": "IN:en"})
    reddit = "https://www.reddit.com/r/IndianStockMarket/search/?" + urlencode(
        {"q": query, "restrict_sr": 1, "sort": "new"})
    screener = f"https://www.screener.in/company/{quote(symbol, safe='')}/"
    return [Item("More news, on Google News", google),
            Item("What people say on Reddit, in r/IndianStockMarket", reddit),
            Item("How it compares with its rivals, on Screener", f"{screener}#peers"),
            Item("Who owns it, and who has been buying or selling, on Screener", f"{screener}#shareholding"),
            Item("Its annual reports and earnings calls, on Screener", f"{screener}#documents")]
