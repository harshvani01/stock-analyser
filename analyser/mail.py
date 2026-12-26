"""The morning email: what's new, and where each of your stocks stands.

It's sent from your own mail account, so only your mail provider sees it. The account's password stays in the data
folder, and is only ever sent to your mail server, over an encrypted connection.
"""
import json
import re
import smtplib
import ssl
from datetime import datetime
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from typing import NamedTuple

from . import holdings, report
from .files import save

ACCOUNT = "email.json"
LAST = "emailed.json"  # when the last email was sent and what it said about each stock, to tell what's new since then
SERVER, PORT = "smtp.gmail.com", 465
TLS_PORT = 465  # encrypted from the start. On any other port, the connection has to switch to it first
TIMEOUT = 20  # seconds to wait for each answer
ADDRESS = re.compile(r"""[^\s@,;:<>()"]+@[^\s@,;:<>()"]+\.[^\s@,;:<>()"]+""")
GROUPED = re.compile(r"[a-z]{4}( [a-z]{4}){3}")  # how Google and Yahoo show an app password


class Account(NamedTuple):
    address: str
    password: str
    to: str
    server: str
    port: int


def read(data):
    """The Account to send from, or None if there isn't one."""
    try:
        return Account(**json.loads((data / ACCOUNT).read_text(encoding="utf-8")))
    except (OSError, TypeError, ValueError):
        return None


def set_up(data, typed, now):
    """Sends an email with the account typed in the Settings form, and saves that if it worked.

    Raises a ValueError that says what's wrong if it didn't.
    """
    account = _account(typed)
    _send_update(data, account, now, [])
    save(data / ACCOUNT, json.dumps(account._asdict(), indent=1), private=True)


def stop(data):
    for name in (ACCOUNT, LAST):
        (data / name).unlink(missing_ok=True)


def last_sent(data):
    """The datetime of the last email, or None."""
    return _read_last(data)[0]


def send_update(data, now, since, failed):
    """Sends an email if there's an account and none was sent since then.

    `failed` has a line for each download that didn't work. Raises a ValueError that says what's wrong if it isn't sent.
    """
    account, last = read(data), last_sent(data)
    if account and (not last or last < since):
        _send_update(data, account, now, failed)


def _account(typed):
    address, password = typed.get("address", ""), typed.get("password", "")
    to, server, port = typed.get("to") or address, typed.get("server") or SERVER, typed.get("port") or str(PORT)
    for each in (address, to):
        if not ADDRESS.fullmatch(each):
            raise ValueError(f"\u201c{each}\u201d isn't an email address")
    if not password:
        raise ValueError("the password is missing")
    if not re.fullmatch(r"[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*", server):
        raise ValueError(f"\u201c{server}\u201d isn't the name of a mail server. They look like {SERVER}")
    if not port.isdecimal() or not 0 < int(port) < 65536:
        raise ValueError(f"\u201c{port}\u201d isn't a port. It's usually 465 or 587")
    if GROUPED.fullmatch(password):
        password = password.replace(" ", "")
    return Account(address, password, to, server, int(port))


def _send_update(data, account, now, failed):
    subject, text, results = write(data, now, failed)
    _send(account, subject, text)
    save(data / LAST, json.dumps({
        "sent": now.isoformat(timespec="seconds"),
        "stocks": {symbol: vars(result) for symbol, result in results.items()}}, ensure_ascii=False))


def _send(account, subject, text):
    message = EmailMessage()
    message["Subject"], message["To"] = subject, account.to
    message["From"] = formataddr(("Stock analyser", account.address))
    message["Date"] = formatdate(localtime=True)
    message["Message-ID"] = make_msgid(domain=account.address.rpartition("@")[2])
    message.set_content(text, cte="quoted-printable")
    context = ssl.create_default_context()
    try:
        if account.port == TLS_PORT:
            server = smtplib.SMTP_SSL(account.server, account.port, timeout=TIMEOUT, context=context)
        else:
            server = smtplib.SMTP(account.server, account.port, timeout=TIMEOUT)
        with server:
            if account.port != TLS_PORT:
                server.starttls(context=context)  # fails if the server can't, so the password is always encrypted
            server.login(account.address, account.password)
            server.send_message(message)
    except (smtplib.SMTPAuthenticationError, UnicodeError):
        hint = (" Gmail only takes an app password, and cancels it when you change your Google password"
                if account.server == SERVER else " Many providers only take an app password")
        raise ValueError(f"{account.server} didn't accept this address and password.{hint}") from None
    except smtplib.SMTPException as error:
        raise ValueError(f"{account.server} didn't accept the email ({error})") from None
    except OSError as error:
        raise ValueError(f"{account.server} can't be reached on port {account.port} ({error})") from None


def write(data, now, failed):
    """(subject, text, {symbol: the report.Report it's based on})"""
    rows = [(stock, result) for stock in report.read_stocks(data) if (result := report.latest(data, stock.symbol))]
    results = {stock.symbol: result for stock, result in rows}
    held, before = holdings.owned(holdings.read(data)), _read_last(data)[1]
    new = [f"{result.name}: {text}" for symbol, result in results.items() if symbol in before
           for text in report.compare(before[symbol], result, holdings.calls(symbol, held))]
    subject = f"Your stocks on {now:%d %b}"
    if before:
        subject += f": {len(new)} change{'' if len(new) == 1 else 's'}" if new else ": nothing new"

    owned = sorted((row for row in rows if row[0].symbol in held), reverse=True,
                   key=lambda row: holdings.worth(held[row[0].symbol], row[1]).value or 0)
    watched = [row for row in rows if row[0].symbol not in held]
    parts = [_section("What's new", [f"- {line}" for line in new])] if new else []
    if owned:
        parts += [_section("Stocks you own", [holdings.summary({stock.symbol: held[stock.symbol] for stock, _ in owned},
                                                               results)]),
                  *(_about(stock, result, held) for stock, result in owned)]
    if watched:
        parts += [_section("Stocks you're watching" if owned else "Your stocks", []),
                  *(_about(stock, result, held) for stock, result in watched)]
    if not rows:
        parts.append("There are no results yet. The stocks you add on the page will be in the next email.")
    if failed:
        parts.append(_section("Couldn't be checked", [f"- {line}" for line in failed]))
    if any(result.held_back and result.unchecked and not result.flags for result in results.values()):
        parts.append("Red flags \u201cnone so far\u201d means that some checks aren't complete. Until they are, "
                     "\u201cBuy\u201d becomes \u201cWait\u201d, and \u201cHold, OK to add\u201d becomes "
                     "\u201cHold, don't add\u201d. Each stock's page says what's missing.")
    parts.append("This is for your own research, not investment advice. To change or stop these emails, open Settings "
                 "on your stock analyser page.")
    return subject, "\n\n".join(parts) + "\n", results


def _read_last(data):
    """(when the last email was sent, {symbol: its report.Report at that time}), or (None, {})"""
    try:
        saved = json.loads((data / LAST).read_text(encoding="utf-8"))
        return datetime.fromisoformat(saved["sent"]), {
            symbol: report.from_saved(values) for symbol, values in saved["stocks"].items()}
    except (OSError, AttributeError, KeyError, TypeError, ValueError):
        return None, {}


def _section(title, lines):
    return "\n".join([title.upper(), *lines])


def _about(stock, result, held):
    """A few lines on where one stock stands."""
    calls = [(label, getattr(result, call)) for label, call in holdings.calls(stock.symbol, held)]
    if len({call for _, call in calls}) == 1:
        lines = [f"{result.name}: {calls[0][1]}"]
    else:
        lines = [result.name, " ".join(f"{label}: {call}." for label, call in calls)]
    missing, reasons = report.needed(stock, result)
    lines += [f"Add its {missing} to rate it."] if missing else reasons
    lines += result.message[:1]
    if result.serious_news:
        lines.append("Some recent headlines sound serious. Read them on its page before you act.")
    rated = "" if result.business == "Not rated" else (
        f"Business: {result.business}. Price: {result.price or 'Unknown'}. ")
    lines.append(f"{rated}Red flags: {len(result.flags) or ('none so far' if result.unchecked else 'none')}.")
    price, where = holdings.latest_price(result)
    if stock.symbol in held:
        lines.append(holdings.describe(held[stock.symbol], result))
    elif price:
        lines.append(f"Latest price: {holdings.rupees(price, 2)} {where}.")
    return "\n".join(lines)
