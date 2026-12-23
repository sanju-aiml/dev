"""Replays spec/conformance.json; the TypeScript suite replays the same file."""

import json
import pathlib

import pytest

from devguard import FakeClock, FixedWindow, LeakyBucket, RetryPolicy, SlidingWindow, TokenBucket, fingerprint

SPEC_PATH = pathlib.Path(__file__).resolve().parents[2] / "spec" / "conformance.json"
if not SPEC_PATH.exists():  # running from an sdist without the repo root
    pytest.skip("conformance spec not available", allow_module_level=True)
SPEC = json.loads(SPEC_PATH.read_text())


@pytest.mark.parametrize("case", SPEC["backoff"])
def test_backoff(case) -> None:
    p = RetryPolicy(
        max_attempts=10,
        base_delay=case["baseDelayMs"] / 1000,
        multiplier=case["multiplier"],
        max_delay=case["maxDelayMs"] / 1000,
    )
    assert [round(p.backoff_cap(a) * 1000, 6) for a in case["attempts"]] == case["expectedCapMs"]


def build(case, clock):
    algo = case["algorithm"]
    if algo == "token_bucket":
        return TokenBucket(case["capacity"], case["rate"], clock=clock)
    if algo == "leaky_bucket":
        return LeakyBucket(case["capacity"], case["rate"], clock=clock)
    if algo == "fixed_window":
        return FixedWindow(case["limit"], case["windowMs"] / 1000, clock=clock)
    return SlidingWindow(case["limit"], case["windowMs"] / 1000, clock=clock)


@pytest.mark.parametrize("case", SPEC["limiters"], ids=lambda c: c["name"])
def test_limiters(case) -> None:
    clock = FakeClock(0)
    limiter = build(case, clock)
    for step in case["steps"]:
        clock._now = step["atMs"] / 1000
        d = limiter.acquire()
        assert d.allowed == step["allowed"], step
        if "remaining" in step:
            assert d.remaining == step["remaining"], step
        if "retryAfterMs" in step:
            assert d.retry_after * 1000 == pytest.approx(step["retryAfterMs"], abs=1e-6), step


@pytest.mark.parametrize("case", SPEC["fingerprints"])
def test_fingerprints(case) -> None:
    assert fingerprint(case["method"], case["path"], case["body"], scope=case["scope"]) == case["expected"]


@pytest.mark.parametrize("case", SPEC["retryAfter"]["cases"], ids=lambda c: repr(c["value"]))
def test_retry_after(case) -> None:
    from devguard import parse_retry_after

    got = parse_retry_after(case["value"], now=SPEC["retryAfter"]["nowMs"] / 1000)
    assert (None if got is None else round(got * 1000)) == case["expectedMs"]
