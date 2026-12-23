# Test and verification report: 1.0.0

Local run on 2026-12-22 from a clean clone of branch `feature/devguard-1.0`, on a 4-vCPU Linux
VM; GitHub Actions results are at the end. Raw JUnit XML and coverage reports are in the release bundle under `artifacts/`.

## Results

| Check | Result |
|---|---|
| Python tests, CPython 3.10.22 / 3.11.18 / 3.12.3 / 3.13.18 (installed wheel) | 187 passed, 0 failed, 0 skipped on each |
| Python Redis tests against a real Redis 7.0.15 server | 7 passed |
| Python flakiness check (15 consecutive full runs) | 15 / 15 passed |
| Python lint (`ruff check`, `ruff format --check`) | pass |
| Python types (`mypy --strict`) | pass, 21 source files |
| Python compile (`compileall`) | pass |
| TypeScript tests, Node.js 22.24.0 (vitest 5) | 104 passed, 0 failed, 0 skipped |
| TypeScript flakiness check (8 consecutive runs) | 8 / 8 passed |
| TypeScript lint (eslint 10, typescript-eslint) | pass |
| TypeScript types (`tsc --noEmit`, strict + `noUncheckedIndexedAccess`) | pass |
| Cross-language conformance (`spec/conformance.json`) | pass in both suites |
| Wheel + sdist build, `twine check` | pass |
| Wheel and sdist install into clean venvs + smoke test | pass; no optional dependency is imported by `import devguard` |
| npm tarball install into a clean project, ESM + CJS + subpaths | pass on Node.js 18.20.8, 20.20.2, 22.24.0 |
| Type declarations consumed by a clean TypeScript project | pass |
| Tree-shaking (esbuild, importing only `Retry`) | unused modules (limiters, cache, idempotency, metrics) absent from bundle |
| Examples (`quickstart`, demo APIs) in both languages | run successfully |
| Workflow lint (actionlint 1.7.12) | pass |
| Injected failing test makes pytest / vitest exit non-zero | yes (exit 1 for both); no `\|\| true` or `continue-on-error` in workflows |

## Coverage

| Package | Statements | Branches | Functions | Lines |
|---|---|---|---|---|
| Python (coverage.py, branch mode) | 1617 statements, 41 missed | 392 branches, 32 partial | n/a | 96% combined |
| TypeScript (v8) | 98.44% | 93.2% | 99.4% | 99.68% |

Lowest-covered Python modules: `integrations/requests.py` (82%), `integrations/httpx.py` (83%)
and `contrib/otel.py` (84%), mostly error branches for non-retryable failures and the
default-meter path.

## Test categories covered

Unit, integration (Starlette TestClient, httpx MockTransport, requests adapter, real Express
server, axios adapter, fetch), async, thread concurrency (barriers, 8-16 threads),
race conditions (half-open single probe under threads and tasks, single-flight, idempotency
duplicates, exact limiter counts under contention), cancellation (retry during backoff, probe
slot release, cache leader cancellation, timeout cleanup), boundary values (token refill,
fixed/sliding window edges, TTL expiry), error paths, storage failures, invalid configuration,
large inputs (long keys hashed), memory growth (10k-200k keys against bounded stores),
event handler failures, public API compatibility, packaging, and cross-language behaviour.

## GitHub Actions (PR #1, 2026-12-23)

All 16 checks passed on GitHub-hosted runners: Python 3.10-3.13, Python with a real Redis
service, Node 22 and 24, runtime checks of the packed tarball on Node 18 and 20, package
build and clean installs, bandit, pip-audit, npm audit, gitleaks, and CodeQL for Python and
JavaScript/TypeScript.

The first CodeQL run reported 18 code-quality alerts (1 error, 2 warnings, 15 notes). The
error, both warnings and the 4 lower notes that pointed at real code were fixed in `c6fde7b`.
The 11 remaining notes are intentional or false positives and are documented on the PR:
3 `except BaseException` blocks that record the failure and re-raise it unchanged, and 8
`...` bodies of Protocol and abstract-method stubs.

## Not verified

| Item | Why |
|---|---|
| macOS and Windows | CI runs on Linux only; add OS matrix entries if needed |
| PyPI / npm publishing | Not requested; requires the maintainer's approval |
