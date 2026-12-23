# Security review: DevGuard 1.0.0

Date: 2026-12-22, rechecked 2026-12-23 for the release candidate. Scope: `python/src/devguard`, `typescript/src`, workflows. This is an
internal review by the maintainers, not an external audit or certification.

## Tools run (actual results)

| Check | Tool | Result |
|---|---|---|
| Python static analysis | bandit 1.9.4, `-r python/src` | 0 issues after fixes (2 low-severity `try/except/pass` findings were fixed by counting errors instead of passing) |
| Python lint security rules | ruff `S` rules | pass |
| Python dependency audit | pip-audit 2.10.1 over all optional and dev dependencies | no known vulnerabilities |
| npm dependency audit | `npm audit` (dev dependencies; there are no runtime dependencies) | 0 vulnerabilities after upgrading to vitest 5 / eslint 10; the initial vitest 3 toolchain had 2 critical and 5 moderate advisories |
| Secret scan | detect-secrets 1.5.0 over the working tree | no secrets; only hits were tool cache files (git-ignored) and SHA-256 test vectors in `spec/conformance.json` (false positives). Sanity check: a planted GitHub-token-shaped string was detected. |
| Secret scan in CI | gitleaks | passed on GitHub Actions (PR #1) |
| Dependency review in CI | actions/dependency-review-action, fails on high or critical | runs on every pull request |
| Supply chain | Actions pinned to commit SHAs, `persist-credentials: false`, least-privilege permissions; release builds CycloneDX SBOMs, `SHA256SUMS` and provenance attestations; OIDC trusted publishing behind manual dispatch and the `release` environment | configured; publishing not run |
| CodeQL | GitHub CodeQL, security-and-quality queries | passed on PR #1 after fixes: no security alerts; 1 quality error and 2 warnings fixed, 11 notes documented as intended or false positives |

Raw outputs: `artifacts/security/` in the release bundle.

## Findings and remediation

| # | Area | Finding | Status |
|---|---|---|---|
| 1 | Cache / policy | Caching could serve one user's response to another if keys omit identity. | Mitigated: `Policy` refuses a cache without an explicit key function; docs require identity in keys; `make_key` hashes typed, canonical JSON. |
| 2 | Cache keys | Concatenation collisions (`"a"+"bc"` vs `"ab"+"c"`). | Fixed by construction: `make_key` hashes a JSON array; fingerprints length-prefix every field. Tests cover both. |
| 3 | Fingerprints | Low-entropy bodies could be brute-forced from a leaked SHA-256. | Optional HMAC `secret`. Sensitive headers (Authorization, Cookie, Proxy-Authorization, Set-Cookie, X-Api-Key) are rejected from fingerprints. |
| 4 | Idempotency | Fingerprint comparison timing. | Constant-time comparison (`hmac.compare_digest`, `timingSafeEqual`). Keys restricted to 1-255 visible ASCII characters. |
| 5 | Resource exhaustion | Unbounded per-key state from attacker-chosen keys. | All stores capped (LRU or oldest-first eviction); limiter keys > 128 chars or with control characters are hashed. Tests touch 10k-200k keys and assert bounds. |
| 6 | Resource exhaustion | Bulkhead queues growing without limit. | `max_queue` / `maxQueue` (default 0 = no queue) and bounded wait. |
| 7 | Retry storms | Infinite or excessive retries. | `max_attempts` capped at 100; full jitter by default; total delay budget and deadlines; `CircuitOpenError` never retried by default. |
| 8 | Log injection | Event attributes could carry CR/LF into logs. | Control characters replaced, values truncated to 256 chars. |
| 9 | Metrics cardinality | High-cardinality labels exhausting memory. | `max_series` cap with a dropped-series counter; recorders only use `type` and `source` as labels. |
| 10 | Error messages | Leaking payloads or keys. | Error messages contain no payloads, keys or fingerprints. |
| 11 | Cancellation leaks | Probe slots or single-flight entries left behind on cancel. | Cancelled probes release their slot; single-flight and in-flight maps are cleaned in `finally`; tests cover leader cancellation. |
| 12 | Deserialization | Unsafe deserialization. | None: nothing is pickled or eval'd; idempotency results are kept as in-process objects. |
| 13 | Redis | Key injection and non-atomic updates. | Keys prefixed and normalized; all decisions are single Lua scripts. Assumptions documented: trusted Redis, synchronized clocks, `StorageError` on outage with explicit fail-open/closed choice in middleware (default closed). |
| 14 | Sync timeouts | Abandoned worker threads. | Documented; `ThreadTimeout` uses a bounded pool. |
| 15 | Proxies | Client IP spoofing via headers. | Middleware keys by direct peer by default; docs explain configuring a trusted proxy. |
| 16 | CI | Token scope. | Workflows default to `contents: read`; only CodeQL and publish jobs get extra scopes; publishing uses OIDC trusted publishing behind a protected environment. |

## Known limitations

- The in-memory idempotency store and single-flight are per process.
- Workflow actions are pinned to major versions, not commit SHAs. Pinning to SHAs
  (Dependabot keeps them current) is recommended before accepting outside contributions.
- No fuzzing has been done yet (see ROADMAP).
