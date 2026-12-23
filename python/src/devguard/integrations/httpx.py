"""HTTPX transports that run each request through a :class:`~devguard.policy.Policy`.

Responses with a status in ``retry_statuses`` are turned into
:class:`RetryableHTTPStatus` so retry and circuit breaker logic sees them as
failures; after the final attempt the last response is returned unchanged.
Only idempotent methods are retried by default. A ``Retry-After`` header on a
retryable response sets the minimum wait before the next attempt.
"""

from __future__ import annotations

from typing import Any

import httpx

from ..policy import Policy
from ..retry import parse_retry_after

__all__ = ["GuardedTransport", "AsyncGuardedTransport", "RetryableHTTPStatus"]

IDEMPOTENT = frozenset({"GET", "HEAD", "OPTIONS", "PUT", "DELETE"})
DEFAULT_STATUSES = frozenset({429, 502, 503, 504})


class RetryableHTTPStatus(Exception):
    def __init__(self, response: httpx.Response) -> None:
        super().__init__(f"HTTP {response.status_code}")
        self.response = response
        #: Seconds from the response's ``Retry-After`` header, honoured by ``Retry``.
        self.retry_after = parse_retry_after(response.headers.get("retry-after"))


class GuardedTransport(httpx.BaseTransport):
    def __init__(
        self,
        policy: Policy,
        transport: httpx.BaseTransport | None = None,
        *,
        retry_statuses: frozenset[int] = DEFAULT_STATUSES,
        methods: frozenset[str] = IDEMPOTENT,
    ) -> None:
        self._policy = policy
        self._inner = transport or httpx.HTTPTransport()
        self._statuses = retry_statuses
        self._methods = methods

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if request.method not in self._methods:
            return self._inner.handle_request(request)

        def send() -> httpx.Response:
            response = self._inner.handle_request(request)
            if response.status_code in self._statuses:
                response.read()
                raise RetryableHTTPStatus(response)
            return response

        try:
            return self._policy.call(send)
        except Exception as exc:
            cause: Any = exc if isinstance(exc, RetryableHTTPStatus) else exc.__cause__
            if isinstance(cause, RetryableHTTPStatus):
                return cause.response
            raise

    def close(self) -> None:
        self._inner.close()


class AsyncGuardedTransport(httpx.AsyncBaseTransport):
    def __init__(
        self,
        policy: Policy,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        retry_statuses: frozenset[int] = DEFAULT_STATUSES,
        methods: frozenset[str] = IDEMPOTENT,
    ) -> None:
        self._policy = policy
        self._inner = transport or httpx.AsyncHTTPTransport()
        self._statuses = retry_statuses
        self._methods = methods

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.method not in self._methods:
            return await self._inner.handle_async_request(request)

        async def send() -> httpx.Response:
            response = await self._inner.handle_async_request(request)
            if response.status_code in self._statuses:
                await response.aread()
                raise RetryableHTTPStatus(response)
            return response

        try:
            return await self._policy.acall(send)
        except Exception as exc:
            cause: Any = exc if isinstance(exc, RetryableHTTPStatus) else exc.__cause__
            if isinstance(cause, RetryableHTTPStatus):
                return cause.response
            raise

    async def aclose(self) -> None:
        await self._inner.aclose()
