import time
from collections import defaultdict, deque
from collections.abc import Callable
from threading import Lock


class RateLimiter:
    """In-memory sliding-window limiter.

    Good enough for a single process. With several workers/servers the counts
    must live in a shared store (e.g. Redis) instead.
    """

    def __init__(
        self,
        max_attempts: int,
        window_seconds: float,
        clock: Callable[[], float] = time.monotonic,
        sweep_every: int = 1000,
    ) -> None:
        self.max_attempts = max_attempts
        self.window = window_seconds
        self._clock = clock
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()
        self._sweep_every = sweep_every
        self._calls = 0

    def hit(self, key: str) -> float | None:
        """Record one attempt for `key`.

        Returns None if allowed, or the number of seconds to wait if blocked.
        """
        now = self._clock()
        with self._lock:
            self._calls += 1
            if self._calls % self._sweep_every == 0:
                self._sweep(now)
            attempts = self._hits[key]
            # drop attempts that are older than the window
            while attempts and now - attempts[0] >= self.window:
                attempts.popleft()
            if len(attempts) >= self.max_attempts:
                return self.window - (now - attempts[0])
            attempts.append(now)
            return None

    def _sweep(self, now: float) -> None:
        """Forget keys whose last attempt is older than the window (called under the lock)."""
        stale = [
            key for key, hits in self._hits.items() if not hits or now - hits[-1] >= self.window
        ]
        for key in stale:
            del self._hits[key]

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
