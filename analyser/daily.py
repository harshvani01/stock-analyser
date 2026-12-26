"""Checks your stocks in the background: every morning, and whenever the web page asks for it.

The first check of the morning also sends the email, if you've set that up.
"""
import json
import threading
import traceback
from datetime import date, datetime, timedelta

from . import mail, report
from .files import save

CHECK_HOUR = 8  # when the previous trading day's stock and fund prices are both out
RETRY, MAX_TRIES = timedelta(hours=1), 4  # how soon to try again if a download failed, and how often in a day


def is_due(last, now):
    """`last` is what the last check saved, or {} if there hasn't been one."""
    if not last:
        return True
    finished = datetime.fromisoformat(last["finished"])
    if finished < _morning(now) <= now:
        return True
    return bool(last["failed"]) and last["tries"] < MAX_TRIES and now - finished >= RETRY


def _morning(now):
    """When that day's check is due."""
    return now.replace(hour=CHECK_HOUR, minute=0, second=0, microsecond=0)


class DailyCheck:
    """`last` says when the last check finished, its warnings, what failed, and how many tries that day had."""

    def __init__(self, data):
        self.data = data
        self._asked, self._running = threading.Event(), False
        try:
            self.last = json.loads((data / "last_check.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.last = {}

    @property
    def busy(self):
        return self._running or self._asked.is_set()

    def ask(self):
        """Check now, or once more if a check is running, because that one may have missed the latest change."""
        self._asked.set()

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while True:
            asked = self._asked.wait(60)
            try:
                if asked or report.read_stocks(self.data) and is_due(self.last, datetime.now()):
                    self._running = True
                    self._asked.clear()
                    self.check()
            except Exception:  # try again in a minute, rather than never checking again
                traceback.print_exc()
            finally:
                self._running = False

    def check(self):
        today = date.today()
        tries = self.last["tries"] if self.last.get("finished", "").startswith(str(today)) else 0
        try:
            outcome = report.check_all(self.data, today)
            warnings, failed = outcome.warnings, outcome.failed
        except Exception as error:
            traceback.print_exc()
            warnings, failed = [], [f"The check stopped halfway ({type(error).__name__}: {error})."]
        failed = [*failed, *self._send_email(failed)]
        self.last = {"finished": datetime.now().isoformat(timespec="seconds"), "warnings": warnings, "failed": failed,
                     "tries": tries + 1}
        save(self.data / "last_check.json", json.dumps(self.last, ensure_ascii=False, indent=1))

    def _send_email(self, failed):
        """Sends the morning email if it's still due. Returns a line that says why if it failed, to try again later."""
        now = datetime.now()
        if now < _morning(now):
            return []
        try:
            mail.send_update(self.data, now, _morning(now), failed)
        except ValueError as error:
            return [f"Couldn't send the morning email: {error}."]
        except Exception as error:
            traceback.print_exc()
            return [f"Couldn't send the morning email ({type(error).__name__}: {error})."]
        return []
