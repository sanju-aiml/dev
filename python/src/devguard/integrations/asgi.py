"""ASGI middleware for Starlette, FastAPI and any ASGI 3 app.

Applies an inbound rate limiter (429 + ``Retry-After``) and an optional
bulkhead (503) per HTTP request. It has no dependency on Starlette.

    app.add_middleware(DevGuardMiddleware, limiter=TokenBucket(100, 50),
                       key_func=client_ip)

``key_func`` receives the ASGI scope. The default keys by the direct peer
address; behind a proxy, supply a function that reads a trusted header.
"""

from __future__ import annotations

import math
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

from ..errors import BulkheadFull, StorageError

Scope = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[MutableMapping[str, Any]]]
Send = Callable[[MutableMapping[str, Any]], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

__all__ = ["DevGuardMiddleware", "client_ip"]


def client_ip(scope: Scope) -> str:
    client = scope.get("client")
    return str(client[0]) if client else "unknown"


async def _respond(send: Send, status: int, body: bytes, headers: list[tuple[bytes, bytes]]) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [(b"content-type", b"application/json"), *headers],
        }
    )
    await send({"type": "http.response.body", "body": body})


class DevGuardMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        *,
        limiter: Any | None = None,
        key_func: Callable[[Scope], str] = client_ip,
        bulkhead: Any | None = None,
        fail_open: bool = False,
        exempt_paths: frozenset[str] = frozenset(),
    ) -> None:
        self.app = app
        self.limiter = limiter
        self.key_func = key_func
        self.bulkhead = bulkhead
        self.fail_open = fail_open
        self.exempt_paths = exempt_paths

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http" or scope.get("path") in self.exempt_paths:
            await self.app(scope, receive, send)
            return
        if self.limiter is not None:
            try:
                decision = self.limiter.acquire(self.key_func(scope))
            except StorageError:
                if not self.fail_open:
                    await _respond(send, 503, b'{"error":"rate limiter unavailable"}', [])
                    return
                decision = None
            if decision is not None and not decision.allowed:
                retry_after = str(max(1, math.ceil(decision.retry_after))).encode()
                await _respond(
                    send,
                    429,
                    b'{"error":"rate limit exceeded"}',
                    [
                        (b"retry-after", retry_after),
                        (b"x-ratelimit-limit", str(decision.limit).encode()),
                        (b"x-ratelimit-remaining", b"0"),
                    ],
                )
                return
        if self.bulkhead is not None:
            try:
                await self.bulkhead.acall(self.app, scope, receive, send)
            except BulkheadFull:
                await _respond(send, 503, b'{"error":"server busy"}', [(b"retry-after", b"1")])
            return
        await self.app(scope, receive, send)
