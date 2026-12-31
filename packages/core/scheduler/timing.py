"""Local time windows and coalesced polling on the active worker."""
from datetime import datetime
import time


def in_window(window, minute=None):
    if not window:
        return True
    left, right = window.split("-")

    def parse(value):
        dt = datetime.strptime(value, "%H:%M")
        return dt.hour * 60 + dt.minute

    start, end = parse(left), parse(right)
    if minute is None:
        now = datetime.now()
        minute = now.hour * 60 + now.minute
    return start <= minute < end if start < end else minute >= start or minute < end


class PollTimer:
    """Only run at round boundaries or during idle waits, on the game worker itself."""
    def __init__(self, stop, callback, seconds, *, immediate=False, clock=time.monotonic):
        self.stop, self.callback, self.seconds, self.clock = stop, callback, seconds, clock
        self.due = clock() + (0 if immediate else seconds)

    def check(self):
        if self.stop.is_set() or self.clock() < self.due:
            return
        self.due = self.clock() + self.seconds
        self.callback()
        # Merge missed ticks. Never queue a second visit behind a slow visit.
        if self.clock() >= self.due:
            self.due = self.clock() + self.seconds

    def wait(self, interval, wait):
        deadline = self.clock() + interval
        if self.due > deadline:
            if wait(interval):
                return True
            # Waking a little late must not push a due visit past the next round.
            self.check()
            return self.stop.is_set()
        self.check()
        while not self.stop.is_set():
            now = self.clock()
            if now >= deadline:
                return False
            if wait(max(0, min(self.due, deadline)-now)):
                return True
            self.check()
        return True

    def standalone(self):
        while not self.stop.is_set():
            self.check()
            if self.stop.wait(max(0, self.due-self.clock())):
                return
