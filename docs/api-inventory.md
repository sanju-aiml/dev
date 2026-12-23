# Public API inventory (1.0.0)

Anything not listed here is internal and may change without notice. These lists are enforced
by `python/tests/test_public_api.py` and `typescript/test/publicApi.test.ts`.

## Python: `devguard`

| Area | Names |
|---|---|
| Clock | `Clock`, `SystemClock`, `FakeClock`, `SYSTEM_CLOCK` |
| Errors | `DevGuardError`, `ConfigurationError`, `RetryError`, `CircuitOpenError`, `RateLimitExceeded`, `DeadlineExceeded`, `IdempotencyConflict`, `IdempotencyInProgress`, `BulkheadFull`, `StorageError` |
| Retry | `Retry`, `RetryPolicy`, `AttemptInfo`, `retry`, `parse_retry_after`, `retry_after_hint` |
| Circuit breaker | `CircuitBreaker`, `CircuitState`, `CircuitSnapshot` |
| Rate limiting | `RateLimiter`, `TokenBucket`, `LeakyBucket`, `FixedWindow`, `SlidingWindow`, `MemoryStore`, `Decision` |
| Cache | `Cache`, `CacheStats`, `make_key` |
| Timeouts | `Deadline`, `deadline_scope`, `current_deadline`, `with_timeout`, `ThreadTimeout` |
| Protection | `fingerprint`, `SingleFlight`, `AsyncSingleFlight`, `IdempotencyGuard`, `MemoryIdempotencyStore` |
| Bulkhead | `Bulkhead`, `AsyncBulkhead` |
| Observability | `Event`, `EventBus`, `InMemoryMetrics`, `MetricsRecorder` |
| Policy | `Policy`, `Fallback` |
| Version | `__version__` |

Submodules: `devguard.ratelimit.redis` (`RedisTokenBucket`, `RedisFixedWindow`, `RedisSlidingWindow`),
`devguard.integrations.asgi` (`DevGuardMiddleware`, `client_ip`), `devguard.integrations.httpx`
(`GuardedTransport`, `AsyncGuardedTransport`, `RetryableHTTPStatus`), `devguard.integrations.requests`
(`GuardedAdapter`, `RetryableHTTPStatus`), `devguard.contrib.otel` (`OpenTelemetryBridge`),
`devguard.protection` (`validate_idempotency_key`, `IdempotencyStore`), `devguard.ratelimit`
(`RateLimitStore`, `normalize_key`).

## TypeScript: `@sanju-aiml/devguard`

Runtime exports: `Bulkhead`, `BulkheadFull`, `Cache`, `CircuitBreaker`, `CircuitOpenError`,
`ConfigurationError`, `DEFAULT_BUCKETS`, `Deadline`, `DeadlineExceeded`, `DevGuardError`, `EventBus`,
`FakeClock`, `FixedWindow`, `IdempotencyConflict`, `IdempotencyGuard`, `IdempotencyInProgress`,
`InMemoryMetrics`, `LeakyBucket`, `MemoryIdempotencyStore`, `MemoryStore`, `MetricsRecorder`, `Policy`,
`RateLimitExceeded`, `RateLimiter`, `Retry`, `RetryError`, `SENSITIVE_HEADERS`, `SYSTEM_CLOCK`,
`SingleFlight`, `SlidingWindow`, `StorageError`, `SystemClock`, `TokenBucket`, `VERSION`, `anySignal`,
`fingerprint`, `isAbortError`, `makeEvent`, `makeKey`, `normalizeKey`, `parseRetryAfter`, `retryAfterHint`, `validateIdempotencyKey`,
`withTimeout`.

Type exports: `Clock`, `DevGuardEvent`, `Handler`, `AttrValue`, `EventBusOptions`, `RetryOptions`,
`AttemptInfo`, `CallOptions`, `CircuitBreakerOptions`, `CircuitState`, `CircuitSnapshot`, `Decision`,
`RateLimitStore`, `LimiterOptions`, `CacheOptions`, `CacheStats`, `FingerprintOptions`, `IdempotencyStore`,
`IdempotencyGuardOptions`, `BulkheadOptions`, `PolicyOptions`, `GuardedFn`.

Subpaths: `/express` (`rateLimitMiddleware`), `/fetch` (`guardedFetch`, `RetryableHttpStatus`,
`IDEMPOTENT`, `DEFAULT_STATUSES`), `/axios` (`guardedAxiosAdapter`, `axiosRetryIf`; types `AxiosLikeConfig`, `AxiosLikeAdapter`).
