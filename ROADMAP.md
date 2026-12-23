# Roadmap

A 90-day plan after 1.0. Items are proposals; dates move with contributor time.

Done before 1.0.0: CodeQL, gitleaks and dependency review run on every pull request, and
workflow actions are pinned to commit SHAs.

## Days 0-30: hardening
- Property-based tests (Hypothesis / fast-check) for limiter and backoff invariants.
- Fuzz `fingerprint` and `make_key` inputs.
- Publish 1.0.0 to PyPI and npm via the manual release workflow, after approval.

## Days 30-60: parity and integrations
- TypeScript Redis rate limiters reusing the Python Lua scripts (tested against a real Redis in CI).
- TypeScript OpenTelemetry bridge.
- Shared `IdempotencyStore` backed by Redis for both languages.
- Django middleware; Fastify plugin; NestJS interceptor.

## Days 60-90: adaptive behaviour
- Adaptive concurrency limit (AIMD / gradient) as an alternative to fixed bulkheads.
- Retry budgets (cap retries as a fraction of total traffic across a client).
- Sliding-window counter limiter (approximate, O(1) memory) next to the exact log.
- Application-level benchmark: a small HTTP service under induced failure, with latency percentiles.

## Not planned
- A plugin system or user-defined policy ordering (see docs/architecture.md for why the order is fixed).
