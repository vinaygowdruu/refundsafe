"""Try something a fixed number of times, with a longer wait each time."""

from collections.abc import Callable

WAITS = [1, 2]  # seconds, so three tries in all


def three_tries[T](action: Callable[[], T], good: Callable[[T], bool], sleep) -> T:
    result = action()
    for wait in WAITS:
        if good(result):
            break
        sleep(wait)
        result = action()
    return result
