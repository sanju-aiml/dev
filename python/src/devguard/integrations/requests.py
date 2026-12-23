"""``requests`` adapter that runs each request through a :class:`~devguard.policy.Policy`.

session = requests.Session()
session.mount("https://", GuardedAdapter(policy))
"""

from __future__ import annotations

from typing import Any

from requests.adapters import HTTPAdapter

from ..policy import Policy
from ..retry import parse_retry_after

__all__ = ["GuardedAdapter", "RetryableHTTPStatus"]

IDEMPOTENT = frozenset({"GET", "HEAD", "OPTIONS", "PUT", "DELETE"})
DEFAULT_STATUSES = frozenset({429, 502, 503, 504})


class RetryableHTTPStatus(Exception):
    def __init__(self, response: Any) -> None:
        super().__init__(f"HTTP {response.status_code}")
        self.response = response
        #: Seconds from the response's ``Retry-After`` header, honoured by ``Retry``.
        self.retry_after = parse_retry_after(response.headers.get("retry-after"))


class GuardedAdapter(HTTPAdapter):
    def __init__(
        self,
        policy: Policy,
        *,
        retry_statuses: frozenset[int] = DEFAULT_STATUSES,
        methods: frozenset[str] = IDEMPOTENT,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._policy = policy
        self._statuses = retry_statuses
        self._methods = methods

    def send(self, request: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        if (request.method or "").upper() not in self._methods:
            return super().send(request, **kwargs)

        def attempt() -> Any:
            response = super(GuardedAdapter, self).send(request, **kwargs)
            if response.status_code in self._statuses:
                raise RetryableHTTPStatus(response)
            return response

        try:
            return self._policy.call(attempt)
        except Exception as exc:
            cause: Any = exc if isinstance(exc, RetryableHTTPStatus) else exc.__cause__
            if isinstance(cause, RetryableHTTPStatus):
                return cause.response
            raise
