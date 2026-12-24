"""Is a title about this company? Change the lists below if a stock's news is missed or isn't really about it."""
import re
import unicodedata

# NSE symbol -> other names that newspapers use. The symbol and the company's own name are always looked for.
ALIASES = {
    "ABBOTINDIA": ["Abbott"],
    "AMBUJACEM": ["Ambuja"],
    "BANKBARODA": ["BoB"],
    "BANKINDIA": ["BoI"],
    "BHARTIARTL": ["Airtel"],
    "CHOLAFIN": ["Chola", "Cholamandalam"],
    "COLPAL": ["Colgate"],
    "DIVISLAB": ["Divi's", "Divi's Labs"],
    "ETERNAL": ["Zomato", "Blinkit"],
    "EXIDEIND": ["Exide"],
    "GODREJCP": ["GCPL"],
    "HINDUNILVR": ["HUL"],
    "ICICIPRULI": ["ICICI Pru Life"],
    "IDFCFIRSTB": ["IDFC"],
    "INDHOTEL": ["IHCL"],
    "LICHSGFIN": ["LIC Housing", "LIC HFL"],
    "LICI": ["LIC"],
    "LT": ["L&T"],
    "M&MFIN": ["M&M Finance", "M&M Financial", "Mahindra Finance"],
    "MAZDOCK": ["Mazagon Dock"],
    "NESTLEIND": ["Nestle"],
    "PIDILITIND": ["Pidilite"],
    "POLICYBZR": ["Policybazaar"],
    "RELIANCE": ["RIL"],
    "SBICARD": ["SBI Cards"],
    "SBIN": ["SBI"],
    "SONACOMS": ["Sona Comstar"],
    "SWIGGY": ["Instamart"],
    "TMCV": ["Tata Motors"],
    "TMPV": ["Tata Motors", "JLR"],
    "TORNTPHARM": ["Torrent Pharma"],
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
ENDINGS = {"company", "corporation", "enterprise", "enterprises", "general", "india", "industries", "institute",
           "insurance", "laboratories", "mobility", "products", "services", "solutions", "technologies"}
TOO_GENERAL = {"central bank", "general insurance", "life insurance"}  # what that would leave of some names

LEGAL = {"limited", "ltd"}
SMALL = {"&", "a", "against", "and", "at", "by", "for", "from", "in", "of", "on", "the", "to", "under", "v", "vs",
         "with"}
WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)?|&")
BREAK = re.compile(r"[,;:|–—\"“”]| - ")  # a name never runs across one of these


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


def search_terms(symbol, name):
    """What people call the company, for searching somewhere else."""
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
