"""What long-term investors say about a stock on ValuePickr, a public forum with a thread for most companies.

Nobody needs an account to read it. Posts are only opinions, so they never change a call. Members share them under
CC BY-NC-SA 3.0: say who wrote them, link to them, and don't make money from them. Only `_fetch` uses the network.
"""
import json
import re
import textwrap
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from . import names
from .files import save

SITE = "https://forum.valuepickr.com"
LICENCE = "https://creativecommons.org/licenses/by-nc-sa/3.0/"
AGENT = "stock-analyser (personal research tool; +https://github.com/harshvani01/stock-analyser)"
PAUSE = 2  # seconds before each request, to go easy on the forum

# Lists of threads, with the time of each one's last post. The recent one goes back 3 days.
ALL_THREADS, RECENT_THREADS = "/sitemap_1.xml", "/sitemap_recent.xml"
ENTRY = re.compile(r"/t/([^/<]+)/(\d+)</loc>\s*<lastmod>([^<]+)")
ADDRESS = re.compile(r"forum\.valuepickr\.com/t/(?:[^/]+/)??([0-9]+)(?![^/?#])")

READ_AGAIN = timedelta(days=7)  # even if nobody wrote anything, so that posts deleted there disappear here too
MAX_POSTS = 3
MAX_AGE = timedelta(days=365)
MIN_LENGTH, MAX_LENGTH = 100, 280  # letters: shorter posts rarely say much, and longer ones are cut
NOT_THEIR_WORDS = {"aside", "blockquote", "pre", "svg", "table"}  # quotes, link previews and pasted figures

OFFLINE = (OSError, HTTPException)
UNREADABLE = (AttributeError, LookupError, TypeError, ValueError)


@dataclass
class Thread:
    """What's saved about a stock's thread. The title is "" if none was found."""
    company: str  # the name it was looked for with
    passed: list = field(default_factory=list)  # numbers of threads that turned out to be about something else
    number: str = ""
    title: str = ""
    activity: str = ""
    posts: list = field(default_factory=list)  # [day, author, likes, text, web address], newest first
    listed: str = ""  # the time of its last post in the list of threads when it was read
    read: str = ""  # the day it was read

    @property
    def link(self):
        return f"{SITE}/t/{self.number}"


class _OwnWords(HTMLParser):
    """Collects the text of a post, without what its author only quoted or pasted."""

    def __init__(self):
        super().__init__()
        self.text, self.skipping, self.depth = "", "", 0

    def handle_starttag(self, tag, attributes):
        if not self.skipping and (tag in NOT_THEIR_WORDS or "lightbox" in (dict(attributes).get("class") or "")):
            self.skipping = tag
        self.depth += tag == self.skipping

    def handle_endtag(self, tag):
        self.depth -= tag == self.skipping
        if not self.depth:
            self.skipping = ""

    def handle_data(self, data):
        if not self.skipping:
            self.text += data


def own_words(post):
    parser = _OwnWords()
    parser.feed(post)
    parser.close()
    return " ".join(re.sub(r"https?://\S+", "", parser.text).split())


def _fetch(path):
    time.sleep(PAUSE)
    with urlopen(Request(SITE + path, headers={"User-Agent": AGENT}), timeout=30) as reply:
        return reply.read()


def _load(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _threads(folder, today):
    """{number: [the title as in its web address, time of its last post]} for the whole forum, updated once a day."""
    saved = _load(folder / "topics.json")
    threads = saved.get("threads", {})
    age = (today - date.fromisoformat(saved["day"])).days if threads else None
    if age == 0:
        return threads
    found = ENTRY.findall(_fetch(RECENT_THREADS if threads and age <= 2 else ALL_THREADS).decode())
    if not found:
        raise ValueError("its list of threads is empty")
    threads |= {number: [title, last] for title, number, last in found}
    save(folder / "topics.json", json.dumps({"day": str(today), "threads": threads}))
    return threads


def _guesses(symbol, name, threads):
    """Numbers of the threads that may be about the company, the likeliest first."""
    found = [(rank, number) for number, (title, _) in threads.items()
             if (rank := names.thread_rank(title.replace("-", " "), symbol, name)) is not None]
    found.sort(key=lambda guess: threads[guess[1]][1], reverse=True)
    return [number for _, number in sorted(found, key=lambda guess: guess[0])]


def _day(text):
    return datetime.fromisoformat(text).astimezone().date()


def _posts_in(topic, days):
    """How many posts it had in the last `days` days. Long threads list only some posts, so this can be a few off."""
    first = next((position for position, days_ago in topic["timeline_lookup"] if days_ago < days), None)
    return topic["posts_count"] - first + 1 if first else 0


def _activity(topic, today):
    age, year = (today - _day(topic["created_at"])).days, _posts_in(topic, 365)
    if not year:
        return f"Nobody has written there since {_day(topic['last_posted_at']):%d %b %Y}."
    month = _posts_in(topic, 30)
    text = f"{month or 'No'} post{'' if month == 1 else 's'} in the 30 days to {today:%d %b %Y}"
    if age < 60:
        return f"{text}."
    usual = year * 30 / min(age, 365)
    return f"{text}, against {f'about {usual:.0f}' if usual >= 1 else 'less than one'} a month over the last year."


def _shorten(text):
    if len(text) <= MAX_LENGTH:
        return text
    return re.sub(r"[\s.,;:!?…-]+$", "…", textwrap.shorten(text, MAX_LENGTH, placeholder="…"))


def _posts(topic, today):
    found = []
    for post in reversed(topic["post_stream"]["posts"]):
        day, text = _day(post["created_at"]), own_words(post["cooked"])
        if post["post_type"] == 1 and not post["hidden"] and len(text) >= MIN_LENGTH and today - day <= MAX_AGE:
            likes = sum(action.get("count", 0) for action in post["actions_summary"] if action["id"] == 2)
            found.append([str(day), post["username"], likes, _shorten(text),
                          f"{SITE}/t/{topic['id']}/{post['post_number']}"])
    return found[:MAX_POSTS]


def _read(number):
    """What the forum has at this number, or None if it was deleted."""
    try:
        return json.loads(_fetch(f"/t/{number}/999999.json"))  # there's no such post, so this gets the last 20
    except HTTPError as error:
        if error.code in (404, 410):
            return None
        raise


def _update_stock(folder, symbol, name, threads, chosen, today):
    saved = find(folder, symbol)
    if not saved or saved.company != name:
        saved = Thread(name)
    guesses = [chosen] if chosen else [number for number in _guesses(symbol, name, threads)
                                       if number not in saved.passed]
    result = Thread(name, saved.passed)
    for number in guesses:
        listed = threads.get(number, ["", ""])[1]
        if (number, listed) == (saved.number, saved.listed) and today - date.fromisoformat(saved.read) < READ_AGAIN:
            return
        print(f"Reading what investors say about {symbol}...", flush=True)
        topic = _read(number)
        if topic is not None and (chosen or names.thread_rank(topic["title"], symbol, name) is not None):
            result = Thread(name, saved.passed, number, topic["title"], _activity(topic, today), _posts(topic, today),
                            listed, str(today))
            break
        result.passed.append(number)
    save(folder / "threads" / f"{symbol}.json", json.dumps(vars(result), ensure_ascii=False, indent=1))


def update(folder, stocks, today):
    """Gets what's new about `stocks`, {symbol: company name}. Returns what failed; saved posts stay in use then."""
    problems = []
    if not stocks:
        return problems
    try:
        threads, chosen = _threads(folder, today), _load(folder / "chosen.json")
        for symbol, name in stocks.items():
            try:
                _update_stock(folder, symbol, name, threads, chosen.get(symbol), today)
            except UNREADABLE as error:  # there may be nothing wrong with the others
                problems.append(f"Couldn't read ValuePickr's thread about {symbol} ({error}).")
    except (*OFFLINE, *UNREADABLE) as error:
        problems.append(f"Couldn't get the latest posts from ValuePickr ({error}).")
    return problems


def find(folder, symbol):
    """The stock's Thread, or None if the forum hasn't been checked for it yet."""
    try:
        return Thread(**json.loads((folder / "threads" / f"{symbol}.json").read_text(encoding="utf-8")))
    except (OSError, TypeError, ValueError):
        return None


def search_link(symbol, name):
    """The forum's own search, for finding a thread by hand. It asks programs not to use that."""
    return f"{SITE}/search?" + urlencode({"q": f"{names.search_terms(symbol, name)[0]} in:title"})


def choose(folder, symbol, address):
    """Uses the thread at this address for the stock from now on. An empty one goes back to finding it by name."""
    found = ADDRESS.search(address)
    if address and not found:
        raise ValueError("a thread's address looks like https://forum.valuepickr.com/t/some-title/12345")
    chosen = _load(folder / "chosen.json")
    chosen.pop(symbol, None)
    if found:
        chosen[symbol] = found[1]
    save(folder / "chosen.json", json.dumps(chosen))


def forget(folder, symbol):
    """Deletes the posts saved for a stock you no longer track."""
    (folder / "threads" / f"{symbol}.json").unlink(missing_ok=True)
