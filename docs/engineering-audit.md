# Initial engineering audit

Date: 2026-12-22.

## What was found

The brief described an existing repository at `github.com/sanju-aiml/devguard` with Python
and TypeScript implementations of retry, circuit breaker, rate limiting, caching, timeouts,
request protection, deduplication, idempotency, observability, policies and integrations
for FastAPI, Starlette, Django, HTTPX, Requests, Express, Fastify, Axios and NestJS.

At audit time that repository could not be inspected:

- GitHub's repository search returned no public repository named `devguard` under `sanju-aiml`.
- The repository was not among those the build environment's GitHub access could see
  (19 other `sanju-aiml` repositories were visible), and attaching it failed with "not found or no access".
- No copy of the code was present in the project files.

Because there was no code to audit, there is no inventory of pre-existing bugs, security
weaknesses or test gaps to report, and no existing public API to stay compatible with.

Note: the project was later published at `github.com/sanju-aiml/dev`; the packages keep the names
`devguard-toolkit` and `@sanju-aiml/devguard`.

## Decision

Build DevGuard 1.0 as a fresh implementation of the described scope, treating the brief's
feature list as requirements. Consequences:

- **Compatibility inventory:** the 1.0 public API (docs/api-inventory.md) is the baseline;
  there is no earlier API to migrate from (see docs/migration.md).
- **Scope delivered vs described:** delivered all core engines in both languages, plus
  bulkheads and fallback. Integrations delivered: ASGI (FastAPI/Starlette), httpx, requests,
  Express, fetch, axios. Not delivered in 1.0: Django, Fastify and NestJS integrations, TypeScript
  Redis limiters and TypeScript OpenTelemetry bridge (on the roadmap).
- If an earlier private codebase exists, it should be compared against docs/api-inventory.md
  before anyone depends on either.

## Risks considered while designing

| Area | Risk | Where handled |
|---|---|---|
| Concurrency | Breaker half-open races; limiter lost updates | Lock-protected transitions; atomic store updates; thread/task race tests |
| Cancellation | Leaked probe slots and in-flight entries | `finally` cleanup; cancellation tests |
| Memory | Unbounded per-key state | Caps on every store; bound tests |
| Correctness | Float time arithmetic at window edges | Conformance fixture; caught and fixed a sliding-window edge case |
| Security | Cache cross-user leaks, key collisions, log injection | See security-audit.md |
| Packaging | ESM/CJS dual package hazards; missing type info | Separate CJS `package.json`, `exports` map, `py.typed`; clean-install smoke tests |
