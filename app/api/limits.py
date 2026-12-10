import time
from collections import deque


class Window:
    """At most `limit` events in `seconds` for a key. Counted in this
    process's memory: right for one server process, not for several."""

    def __init__(self, limit: int, seconds: float):
        self.limit, self.seconds = limit, seconds
        self._events: dict[str, deque[float]] = {}

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        # Keys that never came back would otherwise pile up.
        if len(self._events) > 10_000:
            self._events = {k: v for k, v in self._events.items() if v and now - v[-1] < self.seconds}
        events = self._events.setdefault(key, deque())
        while events and now - events[0] >= self.seconds:
            events.popleft()
        if len(events) >= self.limit:
            return False
        events.append(now)
        return True
