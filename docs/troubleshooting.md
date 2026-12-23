# Troubleshooting

**My function keeps running after a timeout (Python, sync).**
CPython cannot stop a thread. `ThreadTimeout` stops waiting and raises `DeadlineExceeded`;
the worker finishes in the background. Use async code with `with_timeout`, or check
`current_deadline()` inside long loops.

**My function keeps running after a timeout (TypeScript).**
Forward the `signal` your function receives to `fetch`, axios or your driver. A promise
that ignores the signal cannot be stopped.

**Retries never happen.**
Check `retry_on` / `give_up_on` / `retry_if` (Python) or `retryIf` (TypeScript). An open
circuit is not retried by default, and an active deadline stops retrying when the next
backoff would cross it (you then get `DeadlineExceeded`).

**The circuit never opens.**
Only *consecutive* failures count; one success resets the count. Errors matching `ignore`,
not matching `failure_on`, or failing `isFailure` are neutral, as are cancellations.

**`ConfigurationError: cache requires cache_key`.**
Intentional. Pass a function that builds the key from every input that changes the
response, including the caller's identity.

**Rate limits reset unexpectedly.**
The in-memory store evicts least recently used keys when `max_keys` is reached; an evicted
key starts full. Raise `max_keys` or use Redis.

**Redis limiter raises `StorageError`.**
Redis is unreachable or the script failed. The middleware fails closed (503) by default;
set `fail_open=True` / `failOpen: true` if availability matters more than enforcement.

**Sliding/fixed window results differ between servers.**
Redis limiters use the caller's wall clock. Keep servers NTP-synchronized.

**`Using httpx with starlette.testclient is deprecated` warning in tests.**
Comes from Starlette's test client, not DevGuard. Install `httpx2` or filter the warning.

**`require('@sanju-aiml/devguard')` fails.**
Use Node.js 18+. The package ships both CommonJS and ESM builds via its `exports` map.
