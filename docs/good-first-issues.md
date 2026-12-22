# Good first issues

Each task is small, has a clear test, and touches one area. Open an issue to claim one
(or the maintainers will open these as GitHub issues once the repository is public).

1. **Python: `Cache.peek(key)`** that reads without updating LRU order or hit/miss stats.
   Test: LRU order unchanged after peek.
2. **TypeScript: `Cache.peek(key)`**, same as above.
3. **Rate limiter `reset(key)`** in both languages to clear one key's state.
   Test: an exhausted key is allowed again after reset.
4. **`Decision.reset_after` / `resetAfterMs`** for fixed windows (time until the window rolls).
   Test: values at window start and end; update `spec/conformance.json`.
5. **Docs: Django example** using `Policy.call` in a view, until a real middleware exists.
6. **TypeScript: `Bulkhead` abort support**: let queued callers leave when their AbortSignal aborts.
   Test: aborted waiter is removed from the queue and rejects with the abort reason.
7. **Python: `Retry` statistics** (`attempts_total`, `retries_total`) exposed as read-only counters.
8. **Conformance: add bulkhead and breaker scenarios** to `spec/conformance.json` and both replayers.
9. **Benchmarks: contended Python benchmark** (8 threads sharing one `TokenBucket`) with method notes.
10. **TypeScript: Redis token bucket** porting the Python Lua script, with tests against Redis in CI
    (larger; good second issue).
