"""Is a title about this company? Change the lists below if a stock's news is missed or isn't really about it."""
import functools
import re
import unicodedata

# NSE symbol -> other names that people use. The symbol and the company's own name are always looked for.
ALIASES = {
    "ABBOTINDIA": ["Abbott"],
    "AMBUJACEM": ["Ambuja"],
    "AWL": ["Adani Wilmar"],
    "BANKBARODA": ["BoB"],
    "BANKINDIA": ["BoI"],
    "BHARTIARTL": ["Airtel"],
    "CHOLAFIN": ["Chola", "Cholamandalam"],
    "COLPAL": ["Colgate"],
    "DIVISLAB": ["Divi's", "Divi's Labs"],
    "EICHERMOT": ["Royal Enfield"],
    "EIHOTEL": ["Oberoi Hotels"],
    "ETERNAL": ["Zomato", "Blinkit"],
    "EXIDEIND": ["Exide"],
    "FORTIS": ["Fortis Hospitals"],
    "GODREJCP": ["GCPL"],
    "HEROMOTOCO": ["Hero Moto", "Hero Motor"],
    "HINDPETRO": ["HPCL"],
    "HINDUNILVR": ["HUL"],
    "HONASA": ["Honasa", "Mamaearth"],
    "ICICILIFE": ["ICICI Pru Life", "ICICI Prudential Life"],
    "IDEA": ["Vi"],
    "IDFCFIRSTB": ["IDFC"],
    "INDHOTEL": ["IHCL", "Taj Hotels"],
    "IOC": ["IOCL"],
    "JPL": ["Reliance Jio"],
    "JUBLFOOD": ["Domino's"],
    "KPITTECH": ["KPIT"],
    "LICHSGFIN": ["LIC Housing", "LIC HFL"],
    "LICI": ["LIC"],
    "LT": ["L&T"],
    "LTM": ["LTIMindtree"],
    "M&MFIN": ["M&M Finance", "M&M Financial", "Mahindra Finance"],
    "MAZDOCK": ["Mazagon Dock"],
    "NATIONALUM": ["Nalco"],
    "NESTLEIND": ["Nestle", "Maggi"],
    "PAGEIND": ["Jockey"],
    "PIDILITIND": ["Pidilite", "Fevicol"],
    "POLICYBZR": ["Policybazaar"],
    "PVRINOX": ["PVR"],
    "RELIANCE": ["RIL"],
    "SBICARD": ["SBI Cards"],
    "SBIN": ["SBI"],
    "SOBHA": ["Sobha Developers"],
    "SONACOMS": ["Sona Comstar"],
    "SWIGGY": ["Instamart"],
    "TITAN": ["Titan", "Tanishq"],
    "TMCV": ["Tata Motors"],
    "TMPV": ["Tata Motors", "JLR"],
    "TORNTPHARM": ["Torrent Pharma"],
    "TRENT": ["Westside", "Zudio"],
    "ULTRACEMCO": ["UltraTech"],
    "ZYDUSLIFE": ["Zydus"],
}

# Symbols that are also everyday words or people's names. Alone, they count only in capitals: "SAIL", not "Sail".
ORDINARY = {"ace", "arvind", "brigade", "campus", "clean", "graphite", "idea", "intellect", "mankind", "oil",
            "persistent", "prestige", "rain", "rites", "route", "safari", "sail", "sapphire", "star", "swan", "trident"}

# In the news these usually mean the exchange itself, or public sector banks. Alone, they count only in "BSE shares",
# "BSE Ltd" and so on.
SHARES_ONLY = {"bse", "mcx", "psb"}

# One of these right before or after a name makes it someone else: "Reserve Bank of India", "SBI Life".
BEFORE = {"central", "city", "reserve", "south", "state", "union"}
AFTER = {"aluminium", "amc", "anil", "biotech", "capital", "card", "cards", "communications", "energy", "finance",
         "financial", "fund", "funds", "general", "green", "group", "hfl", "home", "hotels", "housing", "infra",
         "infrastructure", "iron", "life", "mf", "mutual", "oil", "power", "research", "securities", "steel", "tech",
         "technology", "wellness"}

# Headlines leave these off the end of a name: "Maruti Suzuki" is Maruti Suzuki India Ltd.
ENDINGS = {"chemicals", "co", "company", "corp", "corporation", "enterprise", "enterprises", "general", "india",
           "industries", "institute", "insurance", "laboratories", "mobility", "products", "services", "solutions",
           "technologies", "technology"}
TOO_GENERAL = {"central bank", "general insurance", "life insurance"}  # what that would leave of some names

LEGAL = {"limited", "ltd"}
SMALL = {"&", "a", "against", "and", "at", "by", "for", "from", "in", "of", "on", "the", "to", "under", "v", "vs",
         "with"}
WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)?|&")
BREAK = re.compile(r"[,;:|–—\"“”]| - ")  # a name never runs across one of these
THREAD_BREAK = re.compile(r"[,;:|–—\"“”~()?!/]|\.\.+|\s-|-\s")

# Many companies' names start with these, so two of them together don't point to one company: "Aditya Birla".
GENERAL = {"aditya", "bank", "bharat", "birla", "central", "energy", "general", "hindustan", "india", "indian",
           "insurance", "life", "national", "new", "oil", "power", "railway", "state", "union", "united"}


def in_headline(title, symbol, name):
    """Newspapers shorten names, so the symbol, ALIASES and the name without its usual ending all count."""
    words = _words(name)
    own = [word.lower() for word in words]
    keys = {_key(text) for text in (symbol, " ".join(words), _shortened(words), *ALIASES.get(symbol, ()))}
    for part, start, end in _matches(title, keys):
        before, found, after = part[start - 1], part[start:end], part[end]
        if not all(re.search(r"[A-Z0-9]", word) for word in found if word not in SMALL):
            continue
        if before.lower() in BEFORE or _is_name(before) and start > 2:  # any first word has a capital
            continue
        if _is_name(after) and after.lower() in AFTER and not any(word.startswith(after.lower()) for word in own):
            continue
        alone = "".join(found)
        if alone.lower() in ORDINARY and not alone.isupper():
            continue
        if alone.lower() in SHARES_ONLY and after.lower() not in LEGAL | {"share", "shares", "stock"}:
            continue
        return True
    return False


def in_official_title(title, name):
    """RBI and SEBI write names in full, and what they say can change a call, so nothing shorter counts here.

    A capitalised word right next to the name makes it another company: "HDFC Bank Securities" isn't HDFC Bank.
    """
    words = _words(name)
    for part, start, end in _matches(title, {_key(" ".join(words))}):
        after = part[end]
        if not _is_name(part[start - 1]) and (after.lower() in LEGAL or len(words) > 1 and not _is_name(after)):
            return True
    return False


def thread_rank(title, symbol, name):
    """How well a forum thread's title fits the company: the lower the better, or None if it's about something else.

    These titles start with the name, like "HDFC Bank Ltd - we understand your world". The title in a thread's web
    address works too, but has no capitals or punctuation, so it's only a first guess.
    """
    words = [word for word in _words(name) if _stem(word)]
    names = {_spell(words): 0}
    for text in (_shortened(words), symbol, *ALIASES.get(symbol, ())):
        names.setdefault(_spell(WORD.findall(text)), 1)
    for count in range(2, len(words)):
        first = _spell(words[:count])
        if len(first) > 4 and not GENERAL.issuperset(word.lower() for word in words[:count]):
            names.setdefault(first, 2)

    ranks = []
    for number, part in enumerate(THREAD_BREAK.split(title)):
        words = re.findall(WORD.pattern + "|-", part)
        for start in range(min(4, len(words))):  # "Curious case of Coal India"
            for end in range(start + 1, len(words) + 1):
                kind = names.get(_spell(words[start:end]))
                if kind is None or not _stem(words[start]) or not _stem(words[end - 1]):  # like "the"
                    continue
                rank = _judge(words, start, end, kind, title.islower())
                if rank is not None and (number == 0 or start == 0 == rank):
                    ranks.append(rank + (3 if start else 0))
    return min(ranks, default=None)


def _judge(words, start, end, kind, guess):
    """`thread_rank` for a name found at words[start:end]. Often the next words show that it's another company."""
    alone = words[start].lower() if end - start == 1 else ""
    ordinary = not ORDINARY.isdisjoint({alone, alone.removesuffix("s")})  # "ideas" too
    if start and (words[start - 1].lower() in BEFORE or ordinary):
        return None
    after = [word.lower() for word in words[end:end + 4]]
    if not after or after[0] in LEGAL | {"-"}:
        if kind == 2:  # "Mahindra & Mahindra Ltd" isn't Mahindra & Mahindra Financial Services
            return None if after else 2
        return 0
    if LEGAL.intersection(after):  # "Trident Techlabs Limited" isn't Trident
        return None
    rank = 1 if alone and kind == 0 else kind
    if guess:
        return rank + (after[0] in AFTER)
    if after[0] in AFTER or rank and _is_name(words[end]) and words[end].isalpha():  # not "Swiggy Q4 results"
        return None
    if alone in SHARES_ONLY or ordinary and not words[start].isupper():
        return None
    return rank


def _spell(words):
    return "".join(map(_stem, words))


@functools.lru_cache(maxsize=None)
def _stem(word):
    """The same for "Organic" and "Organics", "Technology" and "Technologies", "Pharma" and "Pharmaceuticals"."""
    key = _key(word).replace("z", "s")
    if key in {"and", "of", "the"}:
        return ""
    if len(key) < 4 or key == "banks":
        return key
    return re.sub(r"(?<=pharma)ceuticals?$|(?<=lab)orator(?:y|ies)$|(?:ie|y)?s?$", "", key, count=1)


def search_terms(symbol, name):
    """What people call the company, for searching somewhere else. ALIASES are used instead of the symbol."""
    nicknames = [term for term in ALIASES.get(symbol, [symbol]) if term.lower() not in ORDINARY]
    return list(dict.fromkeys([_shortened(_words(name)), *nicknames]))


def _words(name):
    """The words of a company's name, without "The" and "Ltd"."""
    words = [word for word in WORD.findall(name) if word.lower() not in LEGAL]
    return words[1:] if words[:1] in (["The"], ["THE"]) else words


def _shortened(words):
    while words and words[-1].lower() in ENDINGS:
        rest = words[:-1]
        while rest and rest[-1].lower() in SMALL:
            rest = rest[:-1]
        if len([word for word in rest if word.lower() not in SMALL]) < 2 or " ".join(rest).lower() in TOO_GENERAL:
            break
        words = rest
    return " ".join(words)


def _key(text):
    """Plain letters and digits only, so that "Kotak Bank" matches the symbol KOTAKBANK."""
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", text).lower().replace("&", "and"))


def _matches(title, keys):
    """(words, start, end) for each run of words in the title that spells one of `keys`, with "" around the words."""
    if not any(key in _key(title) for key in keys):
        return
    for part in BREAK.split(title):
        words = ["", *WORD.findall(part), ""]
        for start in range(1, len(words) - 1):
            joined = ""
            for end, word in enumerate(words[start:-1], start + 1):
                if joined + _key(word) in keys or joined + _key(re.sub(r"['’]s$", "", word)) in keys:
                    yield words, start, end
                joined += _key(word)


def _is_name(word):
    return word[:1].isupper() and word.lower() not in SMALL
