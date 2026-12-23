# Production readiness audit (PR #1, head c0fb22e)

Date: 2026-12-23. Scope: every source file, test, workflow and manifest on `feature/devguard-1.0`.
Severity: **P1** = wrong behaviour or supply-chain risk, **P2** = missing capability the
brief requires or a footgun, **P3** = polish.

Note: the brief refers to PR #2; the repository has a single pull request, #1, from this branch.

## Findings

| # | Sev | Area | Finding | Plan |
|---|---|---|---|---|
| 1 | P1 | Circuit breaker (both) | A call admitted before a state change can report its result after it. In CLOSED, a stale failure from an earlier cycle counts toward the new failure streak and a stale success resets it. | Tag each admitted call with a state generation; ignore results from an older generation. Regression tests in both languages. |
| 2 | P1 | CI | 15 jobs warn that `actions/checkout@v4`, `setup-python@v5`, `setup-node@v4`, `upload-artifact@v4`, `gitleaks-action@v2` and `codeql-action@v3` run on the deprecated Node 20 runtime; CodeQL v3 is deprecated in Dec 2026. Actions are pinned to tags, not SHAs. | Upgrade to the current Node 24 releases and pin every action to its commit SHA (verified from each upstream repo). |
| 3 | P2 | Retry (both) | `Retry-After` is ignored: `RateLimitExceeded`, `CircuitOpenError` and HTTP 429/503 responses carry a wait time, but retry uses only its own backoff, so it can retry before the server allows. | Use the hint as a lower bound on the delay; give up rather than wait past `max_delay`. Parse the header in the httpx, requests, fetch and axios integrations. |
| 4 | P2 | Retry (both) | `CircuitOpenError` is only excluded through the *default* `give_up_on` (Python) / `retryIf` (TypeScript). Supplying your own filter silently re-enables retrying an open circuit. | Make the exclusion independent of user filters, with an explicit opt-in flag. |
| 5 | P2 | Rate limiter (both) | Only non-blocking `acquire`. Callers who want to wait for capacity must write their own sleep loop. | Add bounded `wait` (sync and async in Python, async in TypeScript) that waits for the reported `retry_after`, capped by a timeout. |
| 6 | P2 | Python versions | Python 3.14 (current stable) is not tested or declared. | Add 3.14 to the CI matrix and classifiers once CI passes. |
| 7 | P2 | Release | No SBOM and no build provenance attestation; npm trusted publishing needs npm 11.5+, but the publish job uses Node 22 (npm 10). | Generate CycloneDX SBOMs for both packages, attest build provenance, publish npm from Node 24. |
| 8 | P2 | Integrations claim | README says FastAPI, but only Starlette is exercised in tests. | Add a FastAPI test, or stop claiming it. |
| 9 | P3 | Python | `listener_errors` / `handler_errors` counters are incremented outside the lock. | Increment under the lock. |
| 10 | P3 | TypeScript retry | `retryIf` is evaluated twice per failure (side effects run twice). | Evaluate once. |
| 11 | P3 | Docs | No GitHub Discussions guidance or list of adoption avenues; no automated link check. | Add `docs/community.md`; add a link check to CI. |
| 12 | P3 | Cache | `get()` cannot distinguish a cached `None`/`undefined` from a miss without `has()` / a sentinel default. | Document; add tests that `get_or_set`/`getOrSet` cache `None`/`undefined`. |

## Checked and found sound

- Token bucket refill arithmetic (incl. clock going backwards), sliding-window float edge
  (fixed earlier), bounded stores, Lua atomicity against real Redis 7.
- Timeout cleanup and cooperative-cancellation documentation in both languages.
- Least-privilege workflow permissions; publishing gated behind manual dispatch + protected environment.
- Package metadata, `py.typed`, ESM/CJS exports, zero runtime dependencies.
- Package names: `devguard-toolkit` on PyPI and `@sanju-aiml/devguard` on npm are both
  unclaimed as of 2026-12-23 (registry lookups return 404). Publishing to the `@sanju-aiml`
  npm scope needs an npm user or organization named `sanju-aiml`.
- CodeQL notes still open on the PR (BaseException re-raise, Protocol stubs) are intended
  behaviour or false positives; explained on each thread.

## Resolution

| # | Status | Commit | Regression tests |
|---|---|---|---|
| 1 | Fixed | `601c4c0` | Python `test_stale_*`, `test_reset_discards_in_flight_results`; TypeScript "stale in-flight results" (3 of its tests fail on the old code) |
| 2 | Fixed | `72cdcb8` | CI run on the PR shows no deprecation annotations |
| 3 | Fixed | `8c4b661` | `test_retry_waits_at_least_retry_after`, `test_retry_after_beyond_max_delay_gives_up`, `test_httpx_honours_retry_after_header`, TypeScript fetch and axios Retry-After tests, conformance `retryAfter` cases |
| 4 | Fixed | `8c4b661` | `test_custom_filters_do_not_reenable_open_circuit_retries`; TypeScript "custom retryIf does not re-enable open-circuit retries" |
| 5 | Fixed | `2e52450` | `test_wait_*`, `test_redis_wait_*` (real Redis and fakeredis); TypeScript "bounded waiting" |
| 6 | Fixed | `72cdcb8` | Python 3.14 CI job |
| 7 | Fixed | `72cdcb8` | Release workflow builds SBOMs, `SHA256SUMS` and provenance attestations; publishing still needs manual dispatch with `publish: true` |
| 8 | Fixed | `4d392de` | `test_fastapi_app` |
| 9 | Fixed | `601c4c0`, `4d392de` | Covered by existing listener/handler isolation tests |
| 10 | Fixed | `8c4b661` | `test_retry_if_evaluated_once_per_failure`; TypeScript "evaluates retryIf once per failure" |
| 11 | Fixed | this commit | `scripts/check_links.py` (CI `docs` job; external links weekly in the Security workflow) |
| 12 | Documented and tested | `4d392de` | `test_none_is_a_cached_value_distinguishable_from_a_miss`; TypeScript "undefined as a value" |

Behaviour changes for anyone who used a pre-release build of this branch: `RetryPolicy.give_up_on`
now defaults to `()` (open circuits are excluded by `retry_open_circuit=False` instead), and the
TypeScript `retryIf` default is `() => true` for the same reason. Retries can now wait longer than
the computed backoff when an error carries `retry_after`; set `respect_retry_after=False` /
`respectRetryAfter: false` to keep the old timing.
