"""Checks your stocks in the background: every morning, and whenever the web page asks for it."""
import json
import threading
import traceback
from datetime import date, datetime, timedelta

from . import report
from .files import save

CHECK_HOUR = 8  # when the previous trading day's stock and fund prices are both out
RETRY, MAX_TRIES = timedelta(hours=1), 4  # how soon to try again if a download failed, and how often in a day


def is_due(last, now):
    """`last` is what the last check saved, or {} if there hasn't been one."""
    if not last:
        return True
    finished = datetime.fromisoformat(last["finished"])
    if finished < now.replace(hour=CHECK_HOUR, minute=0, second=0, microsecond=0) <= now:
        return True
    return bool(last["failed"]) and last["tries"] < MAX_TRIES and now - finished >= RETRY


class DailyCheck:
    """`last` says when the last check finished, its warnings and failed downloads, and how many tries that day had."""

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
        self.last = {"finished": datetime.now().isoformat(timespec="seconds"), "warnings": warnings, "failed": failed,
                     "tries": tries + 1}
        save(self.data / "last_check.json", json.dumps(self.last, ensure_ascii=False, indent=1))
