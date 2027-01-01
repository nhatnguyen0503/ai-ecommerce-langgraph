from app.rate_limit import RateLimiter


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_allows_up_to_max_then_blocks():
    limiter = RateLimiter(max_attempts=3, window_seconds=60, clock=FakeClock())
    assert [limiter.hit("k") for _ in range(3)] == [None, None, None]
    assert limiter.hit("k") is not None


def test_window_slides_and_allows_again():
    clock = FakeClock()
    limiter = RateLimiter(max_attempts=2, window_seconds=60, clock=clock)
    limiter.hit("k")
    limiter.hit("k")
    assert limiter.hit("k") == 60  # blocked, wait the full window
    clock.now = 61  # jump forward in time, no sleep
    assert limiter.hit("k") is None


def test_keys_are_independent():
    limiter = RateLimiter(max_attempts=1, window_seconds=60, clock=FakeClock())
    assert limiter.hit("a") is None
    assert limiter.hit("b") is None


def test_sweep_forgets_keys_outside_the_window():
    clock = FakeClock()
    limiter = RateLimiter(max_attempts=3, window_seconds=60, clock=clock, sweep_every=3)
    limiter.hit("a")
    limiter.hit("b")
    assert set(limiter._hits) == {"a", "b"}

    clock.now = 61  # "a" and "b" are now older than the window
    limiter.hit("c")  # 3rd call -> triggers the sweep

    assert set(limiter._hits) == {"c"}


def test_sweep_keeps_keys_still_inside_the_window():
    clock = FakeClock()
    limiter = RateLimiter(max_attempts=3, window_seconds=60, clock=clock, sweep_every=3)
    limiter.hit("a")
    limiter.hit("b")

    clock.now = 30  # still inside the window
    limiter.hit("c")  # 3rd call -> sweep runs but must keep "a" and "b"

    assert set(limiter._hits) == {"a", "b", "c"}


def test_sweep_does_not_reset_the_limit():
    clock = FakeClock()
    limiter = RateLimiter(max_attempts=2, window_seconds=60, clock=clock, sweep_every=2)
    limiter.hit("k")
    limiter.hit("k")  # 2nd call -> sweep runs, "k" is fresh so it stays
    assert limiter.hit("k") is not None  # still blocked
