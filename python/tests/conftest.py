import pytest

from devguard import EventBus, FakeClock


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(start=1000.0)


@pytest.fixture
def bus() -> EventBus:
    return EventBus()


class Seq:
    """Deterministic random source cycling through given values."""

    def __init__(self, *values: float) -> None:
        self.values = list(values) or [0.5]
        self.i = 0

    def __call__(self) -> float:
        v = self.values[self.i % len(self.values)]
        self.i += 1
        return v
