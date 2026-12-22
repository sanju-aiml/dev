#!/usr/bin/env bash
# Install a built Python artifact into a fresh virtualenv and exercise the public API.
set -euo pipefail
artifact="$(realpath "$1")"
venv="$(mktemp -d)/venv"
python3 -m venv "$venv"
"$venv/bin/pip" install --quiet "$artifact"
cd "$(mktemp -d)"
"$venv/bin/python" -I - <<'PY'
import sys
import devguard
from devguard import CircuitBreaker, Policy, Retry, RetryPolicy, TokenBucket, Cache

calls = {"n": 0}
def flaky():
    calls["n"] += 1
    if calls["n"] < 2:
        raise ConnectionError
    return "ok"

p = Policy(retry=Retry(RetryPolicy(max_attempts=3, base_delay=0, max_delay=0)), circuit_breaker=CircuitBreaker())
assert p.call(flaky) == "ok"
assert TokenBucket(1, 1).acquire().allowed
c = Cache(); c.set("k", 1); assert c.get("k") == 1
assert len(devguard.__all__) >= 50
leaked = [m for m in ("httpx", "requests", "redis", "starlette", "opentelemetry") if m in sys.modules]
assert not leaked, leaked
print("python smoke OK", devguard.__version__, devguard.__file__)
PY
