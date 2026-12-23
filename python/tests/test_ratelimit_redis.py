import os

import pytest

fakeredis = pytest.importorskip("fakeredis")
pytest.importorskip("lupa")

from devguard import ConfigurationError, RateLimitExceeded, StorageError  # noqa: E402
from devguard.ratelimit.redis import RedisFixedWindow, RedisSlidingWindow, RedisTokenBucket  # noqa: E402


class Ms:
    def __init__(self, start: int = 1_000_000) -> None:
        self.now = start

    def __call__(self) -> int:
        return self.now


@pytest.fixture
def client():
    """fakeredis by default; a real server when DEVGUARD_REDIS_URL is set (CI service container)."""
    url = os.environ.get("DEVGUARD_REDIS_URL")
    if url:
        import redis

        real = redis.Redis.from_url(url)
        real.flushdb()
        yield real
        real.flushdb()
        return
    yield fakeredis.FakeRedis()


def test_token_bucket(client) -> None:
    ms = Ms()
    tb = RedisTokenBucket(client, capacity=2, refill_rate=1, now_ms=ms)
    assert tb.acquire("u").allowed and tb.acquire("u").allowed
    d = tb.acquire("u")
    assert not d.allowed and d.retry_after == pytest.approx(1.0)
    ms.now += 1000
    assert tb.acquire("u").allowed
    with pytest.raises(RateLimitExceeded):
        tb.check("u")


def test_fixed_window(client) -> None:
    ms = Ms(10_000)
    fw = RedisFixedWindow(client, limit=2, window=1, now_ms=ms)
    assert fw.acquire().allowed and fw.acquire().allowed
    d = fw.acquire()
    assert not d.allowed and d.retry_after == pytest.approx(1.0)
    ms.now += 1000
    assert fw.acquire().allowed


def test_sliding_window(client) -> None:
    ms = Ms(0)
    sw = RedisSlidingWindow(client, limit=2, window=10, now_ms=ms)
    sw.acquire()
    ms.now += 4000
    sw.acquire()
    d = sw.acquire()
    assert not d.allowed and d.retry_after == pytest.approx(6.0)
    ms.now += 6001
    assert sw.acquire().allowed
    assert not sw.acquire().allowed


def test_sliding_window_same_millisecond_entries_counted(client) -> None:
    ms = Ms(5)
    sw = RedisSlidingWindow(client, limit=3, window=1, now_ms=ms)
    assert sw.acquire(cost=3).allowed
    assert not sw.acquire().allowed


def test_keys_are_prefixed_and_hashed(client) -> None:
    tb = RedisTokenBucket(client, 1, 1, prefix="app:tb", now_ms=Ms())
    tb.acquire("x" * 400)
    keys = [k.decode() for k in client.keys("*")]
    assert all(k.startswith("app:tb:sha256:") for k in keys)


def test_storage_error(client) -> None:
    class Down:
        def register_script(self, src):
            def run(**kw):
                raise ConnectionError("redis down")

            return run

    with pytest.raises(StorageError):
        RedisTokenBucket(Down(), 1, 1).acquire()


def test_validation(client) -> None:
    with pytest.raises(ConfigurationError):
        RedisTokenBucket(client, 1, 0)
    with pytest.raises(ConfigurationError):
        RedisFixedWindow(client, 1, 1, prefix="")
    with pytest.raises(ConfigurationError):
        RedisSlidingWindow(client, 2, 1).acquire(cost=3)


class SharedTime:
    """Clock whose sleeps also advance the limiter's millisecond time source."""

    def __init__(self, ms: Ms) -> None:
        self.ms = ms
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.ms.now / 1000

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.ms.now += round(seconds * 1000)

    async def asleep(self, seconds: float) -> None:
        self.sleep(seconds)


def test_redis_wait_and_timeout(client) -> None:
    ms = Ms()
    t = SharedTime(ms)
    fw = RedisFixedWindow(client, limit=1, window=2, now_ms=ms)
    fw.wait("w", clock=t)
    with pytest.raises(RateLimitExceeded):
        fw.wait("w", timeout=1, clock=t)
    assert t.sleeps == []
    assert fw.wait("w", timeout=3, clock=t).allowed
    assert t.sleeps and sum(t.sleeps) <= 2.0 + 1e-9


async def test_redis_wait_async(client) -> None:
    ms = Ms()
    t = SharedTime(ms)
    tb = RedisTokenBucket(client, capacity=1, refill_rate=1, now_ms=ms)
    await tb.wait_async("a", clock=t)
    assert (await tb.wait_async("a", timeout=2, clock=t)).allowed
    assert t.sleeps == [pytest.approx(1.0)]
