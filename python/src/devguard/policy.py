"""Composable reliability policy.

Execution order (outermost first)::

    fallback
      -> cache            (hit returns immediately; no downstream quota used)
        -> rate limit     (one token per logical call, not per retry)
          -> bulkhead     (one slot held across all retries)
            -> deadline   (total timeout over all attempts)
              -> retry
                -> circuit breaker   (each attempt counts)
                  -> attempt timeout (async only)
                    -> your function

The order is fixed and documented rather than user-defined: getting it wrong
(e.g. retrying outside the rate limiter, or caching behind a circuit breaker)
produces subtle bugs. Each stage is optional.

Caching requires an explicit ``cache_key`` function. DevGuard will not derive
cache keys from arguments implicitly, because a key that omits the caller's
identity would serve one user's data to another.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Generic, TypeVar, cast

from .bulkhead import AsyncBulkhead, Bulkhead
from .cache import Cache
from .circuit_breaker import CircuitBreaker
from .errors import ConfigurationError
from .ratelimit.base import RateLimiter
from .retry import Retry
from .timeout import deadline_scope, with_timeout

__all__ = ["Policy", "Fallback"]

T = TypeVar("T")


@dataclass(frozen=True)
class Fallback(Generic[T]):
    """Return ``handler(exc)`` instead of raising when ``exc`` matches ``on``."""

    handler: Callable[[BaseException], T]
    on: tuple[type[BaseException], ...] = (Exception,)


@dataclass
class Policy:
    retry: Retry | None = None
    circuit_breaker: CircuitBreaker | None = None
    rate_limiter: RateLimiter[Any] | Any | None = None
    rate_limit_key: Callable[..., str] | None = None
    cache: Cache[Any] | None = None
    cache_key: Callable[..., str] | None = None
    bulkhead: Bulkhead | None = None
    async_bulkhead: AsyncBulkhead | None = None
    timeout: float | None = None
    """Total deadline in seconds over all attempts."""
    attempt_timeout: float | None = None
    """Per-attempt timeout (async only)."""
    fallback: Fallback[Any] | None = None
    name: str = "policy"

    def __post_init__(self) -> None:
        if self.cache is not None and self.cache_key is None:
            raise ConfigurationError(
                "cache requires cache_key: build keys that include the caller's identity"
            )
        if self.timeout is not None and not self.timeout > 0:
            raise ConfigurationError("timeout must be > 0")
        if self.attempt_timeout is not None and not self.attempt_timeout > 0:
            raise ConfigurationError("attempt_timeout must be > 0")
        if (self.timeout is not None and self.attempt_timeout is not None
                and self.attempt_timeout > self.timeout):
            raise ConfigurationError("attempt_timeout must not exceed timeout")

    # -- sync ---------------------------------------------------------------
    def call(self, fn: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
        if self.attempt_timeout is not None:
            raise ConfigurationError("attempt_timeout is only supported by acall()")
        try:
            return self._sync_cached(fn, args, kwargs)
        except BaseException as exc:
            if self.fallback is not None and isinstance(exc, self.fallback.on) and isinstance(exc, Exception):
                return self.fallback.handler(exc)  # type: ignore[no-any-return]
            raise

    def _sync_cached(self, fn: Callable[..., T], args: tuple[Any, ...], kwargs: dict[str, Any]) -> T:
        if self.cache is not None and self.cache_key is not None:
            key = self.cache_key(*args, **kwargs)
            return cast(T, self.cache.get_or_set(key, lambda: self._sync_limited(fn, args, kwargs)))
        return self._sync_limited(fn, args, kwargs)

    def _sync_limited(self, fn: Callable[..., T], args: tuple[Any, ...], kwargs: dict[str, Any]) -> T:
        if self.rate_limiter is not None:
            key = self.rate_limit_key(*args, **kwargs) if self.rate_limit_key else "default"
            self.rate_limiter.check(key)
        if self.bulkhead is not None:
            return cast(T, self.bulkhead.call(self._sync_deadline, fn, args, kwargs))
        return self._sync_deadline(fn, args, kwargs)

    def _sync_deadline(self, fn: Callable[..., T], args: tuple[Any, ...], kwargs: dict[str, Any]) -> T:
        if self.timeout is None:
            return self._sync_retry(fn, args, kwargs)
        clock = self.retry.clock if self.retry is not None else None
        with deadline_scope(self.timeout, clock) if clock else deadline_scope(self.timeout):
            return self._sync_retry(fn, args, kwargs)

    def _sync_retry(self, fn: Callable[..., T], args: tuple[Any, ...], kwargs: dict[str, Any]) -> T:
        def attempt() -> T:
            if self.circuit_breaker is not None:
                return self.circuit_breaker.call(fn, *args, **kwargs)
            return fn(*args, **kwargs)

        if self.retry is not None:
            return self.retry.call(attempt)
        return attempt()

    # -- async --------------------------------------------------------------
    async def acall(self, fn: Callable[..., Awaitable[T]], /, *args: Any, **kwargs: Any) -> T:
        try:
            if self.cache is not None and self.cache_key is not None:
                key = self.cache_key(*args, **kwargs)
                result = await self.cache.aget_or_set(key, lambda: self._async_limited(fn, args, kwargs))
                return cast(T, result)
            return await self._async_limited(fn, args, kwargs)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if self.fallback is not None and isinstance(exc, self.fallback.on):
                return self.fallback.handler(exc)  # type: ignore[no-any-return]
            raise

    async def _async_limited(self, fn: Callable[..., Awaitable[T]], args: tuple[Any, ...],
                             kwargs: dict[str, Any]) -> T:
        if self.rate_limiter is not None:
            key = self.rate_limit_key(*args, **kwargs) if self.rate_limit_key else "default"
            self.rate_limiter.check(key)
        if self.async_bulkhead is not None:
            return await self.async_bulkhead.acall(self._async_deadline, fn, args, kwargs)
        return await self._async_deadline(fn, args, kwargs)

    async def _async_deadline(self, fn: Callable[..., Awaitable[T]], args: tuple[Any, ...],
                              kwargs: dict[str, Any]) -> T:
        if self.timeout is None:
            return await self._async_retry(fn, args, kwargs)
        clock = self.retry.clock if self.retry is not None else None
        with deadline_scope(self.timeout, clock) if clock else deadline_scope(self.timeout):
            return await with_timeout(lambda: self._async_retry(fn, args, kwargs))

    async def _async_retry(self, fn: Callable[..., Awaitable[T]], args: tuple[Any, ...],
                           kwargs: dict[str, Any]) -> T:
        async def invoke() -> T:
            if self.attempt_timeout is not None:
                return await with_timeout(lambda: fn(*args, **kwargs), self.attempt_timeout)
            return await fn(*args, **kwargs)

        async def attempt() -> T:
            if self.circuit_breaker is not None:
                return await self.circuit_breaker.acall(invoke)
            return await invoke()

        if self.retry is not None:
            return await self.retry.acall(attempt)
        return await attempt()

    # -- inspection ---------------------------------------------------------
    def health(self) -> dict[str, Any]:
        """Point-in-time view of the policy's stateful components."""
        out: dict[str, Any] = {"name": self.name}
        if self.circuit_breaker is not None:
            out["circuit"] = self.circuit_breaker.state.value
        if self.cache is not None:
            s = self.cache.stats()
            out["cache"] = {"size": s.size, "hits": s.hits, "misses": s.misses}
        if self.bulkhead is not None:
            out["bulkhead_active"] = self.bulkhead.active
        if self.async_bulkhead is not None:
            out["bulkhead_active"] = self.async_bulkhead.active
        return out
