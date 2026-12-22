import asyncio
import threading

import pytest

from devguard import AsyncBulkhead, Bulkhead, BulkheadFull, ConfigurationError


def test_sync_rejects_when_full() -> None:
    bh = Bulkhead(2)
    gate = threading.Event()
    entered = threading.Barrier(3)

    def hold() -> None:
        entered.wait()
        gate.wait(5)

    ts = [threading.Thread(target=bh.call, args=(hold,)) for _ in range(2)]
    for t in ts:
        t.start()
    entered.wait()
    assert bh.active == 2
    with pytest.raises(BulkheadFull):
        bh.call(lambda: None)
    gate.set()
    for t in ts:
        t.join()
    assert bh.active == 0
    assert bh.call(lambda: 5) == 5


def test_sync_queue_waits() -> None:
    bh = Bulkhead(1, max_queue=1, max_wait=2)
    gate = threading.Event()
    started = threading.Event()

    def hold() -> None:
        started.set()
        gate.wait(5)

    t = threading.Thread(target=bh.call, args=(hold,))
    t.start()
    started.wait()
    result = []
    waiter = threading.Thread(target=lambda: result.append(bh.call(lambda: "ran")))
    waiter.start()
    gate.set()
    waiter.join()
    t.join()
    assert result == ["ran"]


def test_sync_queue_timeout() -> None:
    bh = Bulkhead(1, max_queue=1, max_wait=0.02)
    gate = threading.Event()
    started = threading.Event()

    def hold() -> None:
        started.set()
        gate.wait(5)

    t = threading.Thread(target=bh.call, args=(hold,))
    t.start()
    started.wait()
    with pytest.raises(BulkheadFull):
        bh.call(lambda: None)
    gate.set()
    t.join()


def test_releases_on_exception() -> None:
    bh = Bulkhead(1)

    def bad() -> None:
        raise ValueError

    with pytest.raises(ValueError):
        bh.call(bad)
    assert bh.active == 0


async def test_async_bulkhead() -> None:
    bh = AsyncBulkhead(2, max_queue=1, max_wait=1)
    peak = 0
    running = 0

    async def work() -> None:
        nonlocal peak, running
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.01)
        running -= 1

    results = await asyncio.gather(*(bh.acall(work) for _ in range(5)), return_exceptions=True)
    rejected = [r for r in results if isinstance(r, BulkheadFull)]
    assert peak <= 2 and len(rejected) == 2
    assert bh.active == 0


async def test_async_queue_timeout() -> None:
    bh = AsyncBulkhead(1, max_queue=5, max_wait=0.01)

    async def slow() -> None:
        await asyncio.sleep(0.1)

    results = await asyncio.gather(bh.acall(slow), bh.acall(slow), return_exceptions=True)
    assert isinstance(results[1], BulkheadFull)


@pytest.mark.parametrize("kw", [{"max_concurrent": 0}, {"max_concurrent": 1, "max_queue": -1},
                                {"max_concurrent": 1, "max_wait": -1}])
def test_invalid(kw) -> None:
    with pytest.raises(ConfigurationError):
        Bulkhead(**kw)
