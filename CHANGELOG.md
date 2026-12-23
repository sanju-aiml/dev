# Changelog

All notable changes are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [1.0.0] - unreleased

First release of both packages, built as a fresh implementation (no earlier public
repository was available to migrate from; see docs/engineering-audit.md).

### Added
- Python package `devguard-toolkit` (Python 3.10-3.14) and npm package `@sanju-aiml/devguard` (Node.js 18+).
- Retry with capped exponential backoff, full jitter, retry filters, total delay budget, deadline awareness, attempt metadata and `Retry-After` support. Open circuits are never retried unless opted in.
- Circuit breaker with closed/open/half-open states, configurable half-open concurrency and success threshold, state-change listeners and events. Results of calls started before a state change are ignored.
- Rate limiters: token bucket, leaky bucket, fixed window, exact sliding window; bounded in-memory store; bounded `wait` helpers (sync, async, AbortSignal); Redis implementations (Python) using atomic Lua scripts.
- TTL + LRU cache with single-flight `get_or_set` / `getOrSet`, prefix invalidation, statistics and deterministic `make_key` / `makeKey`.
- Deadlines, async timeouts with cancellation (asyncio / AbortSignal), and a documented sync `ThreadTimeout` (Python).
- Request fingerprints (SHA-256 / HMAC, identical across languages), idempotency guard, single-flight deduplication.
- Bulkheads with bounded queues.
- Non-global event bus, bounded in-memory metrics, OpenTelemetry bridge (Python).
- `Policy` composition with a fixed, documented execution order and fallback.
- Integrations: ASGI (FastAPI, Starlette), httpx, requests; Express, fetch, axios.
- Cross-language conformance fixture `spec/conformance.json`.
- CI (Python 3.10-3.14, Node 22/24 tests, Node 18/20 runtime checks, real Redis), security workflow (bandit, pip-audit, npm audit, gitleaks, CodeQL, dependency review), manual release workflow with trusted publishing, CycloneDX SBOMs and build provenance attestations. Actions pinned to commit SHAs.
- Benchmarks, runnable examples and full documentation; tests check that every documented example compiles (TypeScript type-checks against the API) and that the README Python examples run.

### Security
- See docs/security-audit.md for the 1.0 review and its findings.
