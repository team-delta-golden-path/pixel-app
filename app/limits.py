"""Rate limits. Each limit is a bucket of tokens that refills steadily; every click takes one."""

import threading
import time


class Limit:
    def __init__(self, per_second, burst, clock=time.monotonic):
        self.per_second = per_second
        self.burst = burst
        self.clock = clock
        self.tokens = burst
        self.updated = clock()

    def refill(self):
        now = self.clock()
        self.tokens = min(self.burst, self.tokens + (now - self.updated) * self.per_second)
        self.updated = now

    def ready(self):
        self.refill()
        return self.tokens >= 1


class ClickLimits:
    """One limit per browser and one for everyone.

    A browser picks its own ID, so someone with the key could fake new ones. The limit for
    everyone still holds then. IP addresses are not used: the load balancer hides them.
    """

    MAX_BROWSERS = 2000

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.Lock()
        self.everyone = Limit(40, 80, clock)
        self.browsers = {}

    def allow(self, browser):
        with self.lock:
            limit = self.browsers.pop(browser, None) or Limit(5, 15, self.clock)
            self.browsers[browser] = limit  # newest last, so the oldest is dropped first
            if len(self.browsers) > self.MAX_BROWSERS:
                del self.browsers[next(iter(self.browsers))]
            if not limit.ready() or not self.everyone.ready():
                return False
            limit.tokens -= 1
            self.everyone.tokens -= 1
            return True


class SingleLimit:
    def __init__(self, per_second, burst):
        self.lock = threading.Lock()
        self.limit = Limit(per_second, burst)

    def allow(self):
        with self.lock:
            if not self.limit.ready():
                return False
            self.limit.tokens -= 1
            return True
