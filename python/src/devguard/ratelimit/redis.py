"""Redis-backed rate limiters (optional; requires ``pip install devguard-toolkit[redis]``).

Each decision is a single Lua script, so it is atomic on the Redis server.

Distributed limitations:

* Time comes from the calling process's clock (milliseconds since epoch by
  default). Clients must have reasonably synchronized clocks (NTP); skew
  between clients shifts window boundaries by the skew amount.
* With Redis Cluster each key lives on one shard; limits are per key.
* If Redis is unavailable, :class:`~devguard.errors.StorageError` is raised.
  Choose explicitly whether to fail open or closed by catching it.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from .._clock import SYSTEM_CLOCK, Clock
from ..errors import ConfigurationError, RateLimitExceeded, StorageError
from .base import Decision, await_capacity, normalize_key, wait_for_capacity

__all__ = ["RedisTokenBucket", "RedisFixedWindow", "RedisSlidingWindow"]

_BUCKET_LUA = """
local key = KEYS[1]
local capacity = tonumber(ARGV[1])
local rate = tonumber(ARGV[2])
local now = tonumber(ARGV[3])
local cost = tonumber(ARGV[4])
local ttl = tonumber(ARGV[5])
local data = redis.call('HMGET', key, 'tokens', 'ts')
local tokens = tonumber(data[1])
local ts = tonumber(data[2])
if tokens == nil then
  tokens = capacity
  ts = now
end
local elapsed = math.max(0, now - ts)
tokens = math.min(capacity, tokens + elapsed * rate)
local allowed = 0
local retry = 0
if tokens >= cost then
  tokens = tokens - cost
  allowed = 1
else
  retry = (cost - tokens) / rate
end
redis.call('HSET', key, 'tokens', tostring(tokens), 'ts', tostring(now))
redis.call('PEXPIRE', key, ttl)
return {allowed, tostring(tokens), tostring(retry)}
"""

_FIXED_WINDOW = """
local key = KEYS[1]
local limit = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local cost = tonumber(ARGV[3])
local now_ms = tonumber(ARGV[4])
local index = math.floor(now_ms / window_ms)
local wkey = key .. ':' .. index
local count = tonumber(redis.call('GET', wkey) or '0')
if count + cost <= limit then
  count = redis.call('INCRBY', wkey, cost)
  redis.call('PEXPIRE', wkey, window_ms)
  return {1, limit - count, 0}
end
return {0, limit - count, (index + 1) * window_ms - now_ms}
"""

_SLIDING_WINDOW = """
local key = KEYS[1]
local limit = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local cost = tonumber(ARGV[3])
local now_ms = tonumber(ARGV[4])
local seq_key = key .. ':seq'
redis.call('ZREMRANGEBYSCORE', key, '-inf', now_ms - window_ms)
local count = redis.call('ZCARD', key)
if count + cost <= limit then
  for i = 1, cost do
    local seq = redis.call('INCR', seq_key)
    redis.call('ZADD', key, now_ms, tostring(now_ms) .. '-' .. tostring(seq))
  end
  redis.call('PEXPIRE', key, window_ms)
  redis.call('PEXPIRE', seq_key, window_ms)
  return {1, limit - count - cost, 0}
end
local needed = count + cost - limit
local oldest = redis.call('ZRANGE', key, needed - 1, needed - 1, 'WITHSCORES')
local retry = 0
if oldest[2] then
  retry = tonumber(oldest[2]) + window_ms - now_ms
end
return {0, limit - count, retry}
"""


def _wall_ms() -> int:
    return time.time_ns() // 1_000_000


class _RedisLimiter:
    _script_src: str

    def __init__(self, client: Any, *, limit: int, prefix: str, now_ms: Callable[[], int] = _wall_ms) -> None:
        if not isinstance(limit, int) or limit < 1:
            raise ConfigurationError("limit/capacity must be an integer >= 1")
        if not prefix or not prefix.isprintable():
            raise ConfigurationError("prefix must be a non-empty printable string")
        self.limit = limit
        self._client = client
        self._prefix = prefix
        self._now_ms = now_ms
        self._script = client.register_script(self._script_src)

    def _key(self, key: str) -> str:
        return f"{self._prefix}:{normalize_key(key)}"

    def _run(self, key: str, args: list[Any]) -> list[Any]:
        try:
            return list(self._script(keys=[self._key(key)], args=args))
        except Exception as exc:
            raise StorageError("redis rate limit operation failed") from exc

    def _validate_cost(self, cost: int) -> None:
        if not isinstance(cost, int) or cost < 1:
            raise ConfigurationError("cost must be an integer >= 1")
        if cost > self.limit:
            raise ConfigurationError("cost exceeds the limiter's capacity and can never succeed")

    def check(self, key: str = "default", cost: int = 1) -> Decision:
        decision: Decision = self.acquire(key, cost)  # type: ignore[attr-defined]
        if not decision.allowed:
            raise RateLimitExceeded(decision.retry_after, decision.limit)
        return decision

    def wait(
        self, key: str = "default", cost: int = 1, timeout: float | None = None, clock: Clock = SYSTEM_CLOCK
    ) -> Decision:
        """Block until capacity is available or ``timeout`` seconds pass (see ``RateLimiter.wait``)."""
        return wait_for_capacity(self.acquire, clock, key, cost, timeout)  # type: ignore[attr-defined]

    async def wait_async(
        self, key: str = "default", cost: int = 1, timeout: float | None = None, clock: Clock = SYSTEM_CLOCK
    ) -> Decision:
        """Async :meth:`wait`."""
        return await await_capacity(self.acquire, clock, key, cost, timeout)  # type: ignore[attr-defined]


class RedisTokenBucket(_RedisLimiter):
    _script_src = _BUCKET_LUA

    def __init__(
        self,
        client: Any,
        capacity: int,
        refill_rate: float,
        *,
        prefix: str = "devguard:tb",
        now_ms: Callable[[], int] = _wall_ms,
    ) -> None:
        super().__init__(client, limit=capacity, prefix=prefix, now_ms=now_ms)
        if not refill_rate > 0:
            raise ConfigurationError("refill_rate must be > 0")
        self.refill_rate = float(refill_rate)
        # Keep state until the bucket would be full again, plus a margin.
        self._ttl_ms = int((capacity / self.refill_rate) * 1000) + 1000

    def acquire(self, key: str = "default", cost: int = 1) -> Decision:
        self._validate_cost(cost)
        now = self._now_ms() / 1000.0
        allowed, tokens, retry = self._run(key, [self.limit, self.refill_rate, now, cost, self._ttl_ms])
        return Decision(bool(int(allowed)), self.limit, int(float(tokens)), float(retry))


class RedisFixedWindow(_RedisLimiter):
    _script_src = _FIXED_WINDOW

    def __init__(
        self,
        client: Any,
        limit: int,
        window: float,
        *,
        prefix: str = "devguard:fw",
        now_ms: Callable[[], int] = _wall_ms,
    ) -> None:
        super().__init__(client, limit=limit, prefix=prefix, now_ms=now_ms)
        if not window > 0:
            raise ConfigurationError("window must be > 0")
        self._window_ms = max(1, int(window * 1000))

    def acquire(self, key: str = "default", cost: int = 1) -> Decision:
        self._validate_cost(cost)
        allowed, remaining, retry_ms = self._run(key, [self.limit, self._window_ms, cost, self._now_ms()])
        return Decision(bool(int(allowed)), self.limit, int(remaining), float(retry_ms) / 1000.0)


class RedisSlidingWindow(_RedisLimiter):
    _script_src = _SLIDING_WINDOW

    def __init__(
        self,
        client: Any,
        limit: int,
        window: float,
        *,
        prefix: str = "devguard:sw",
        now_ms: Callable[[], int] = _wall_ms,
    ) -> None:
        super().__init__(client, limit=limit, prefix=prefix, now_ms=now_ms)
        if not window > 0:
            raise ConfigurationError("window must be > 0")
        self._window_ms = max(1, int(window * 1000))

    def acquire(self, key: str = "default", cost: int = 1) -> Decision:
        self._validate_cost(cost)
        allowed, remaining, retry_ms = self._run(key, [self.limit, self._window_ms, cost, self._now_ms()])
        return Decision(bool(int(allowed)), self.limit, int(remaining), float(retry_ms) / 1000.0)
