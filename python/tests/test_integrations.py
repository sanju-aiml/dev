import asyncio

import pytest
from conftest import Seq

from devguard import AsyncBulkhead, FakeClock, Policy, Retry, RetryPolicy, StorageError, TokenBucket
from devguard.integrations.asgi import DevGuardMiddleware

httpx = pytest.importorskip("httpx")


async def hello_app(scope, receive, send):
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"hi"})


async def asgi_get(app, path="/", client=("1.2.3.4", 1)):
    sent = []

    async def receive():
        return {"type": "http.request", "body": b""}

    async def send(msg):
        sent.append(msg)

    await app({"type": "http", "path": path, "client": client, "method": "GET", "headers": []}, receive, send)
    return sent[0]["status"], dict(sent[0]["headers"])


async def test_asgi_rate_limit(clock: FakeClock) -> None:
    app = DevGuardMiddleware(hello_app, limiter=TokenBucket(2, 1, clock=clock))
    assert (await asgi_get(app))[0] == 200
    assert (await asgi_get(app))[0] == 200
    status, headers = await asgi_get(app)
    assert status == 429 and headers[b"retry-after"] == b"1"
    assert (await asgi_get(app, client=("5.6.7.8", 1)))[0] == 200
    assert (await asgi_get(app, client=None))[0] == 200


async def test_asgi_exempt_and_non_http(clock: FakeClock) -> None:
    app = DevGuardMiddleware(
        hello_app, limiter=TokenBucket(1, 0.001, clock=clock), exempt_paths=frozenset({"/health"})
    )
    for _ in range(3):
        assert (await asgi_get(app, "/health"))[0] == 200
    called = []

    async def inner(scope, r, s):
        called.append(scope["type"])

    await DevGuardMiddleware(inner, limiter=TokenBucket(1, 1))({"type": "lifespan"}, None, None)
    assert called == ["lifespan"]


async def test_asgi_store_failure_fail_closed_and_open() -> None:
    class Broken:
        def acquire(self, key):
            raise StorageError("down")

    assert (await asgi_get(DevGuardMiddleware(hello_app, limiter=Broken())))[0] == 503
    assert (await asgi_get(DevGuardMiddleware(hello_app, limiter=Broken(), fail_open=True)))[0] == 200


async def test_asgi_bulkhead() -> None:
    gate = asyncio.Event()

    async def slow_app(scope, receive, send):
        await gate.wait()
        await hello_app(scope, receive, send)

    app = DevGuardMiddleware(slow_app, bulkhead=AsyncBulkhead(1))
    first = asyncio.create_task(asgi_get(app))
    await asyncio.sleep(0)
    assert (await asgi_get(app))[0] == 503
    gate.set()
    assert (await first)[0] == 200


@pytest.mark.filterwarnings("ignore:Using `httpx` with `starlette.testclient`")
def test_starlette_fastapi_style() -> None:
    pytest.importorskip("starlette")
    from starlette.applications import Starlette
    from starlette.responses import PlainTextResponse
    from starlette.routing import Route
    from starlette.testclient import TestClient

    app = Starlette(routes=[Route("/", lambda r: PlainTextResponse("ok"))])
    app.add_middleware(DevGuardMiddleware, limiter=TokenBucket(1, 0.001))
    with TestClient(app) as c:
        assert c.get("/").status_code == 200
        r = c.get("/")
        assert r.status_code == 429 and "retry-after" in r.headers


def _policy(clock: FakeClock, attempts: int = 3) -> Policy:
    return Policy(retry=Retry(RetryPolicy(max_attempts=attempts), clock=clock, random=Seq(0)))


def test_httpx_transport_retries_5xx(clock: FakeClock) -> None:
    from devguard.integrations.httpx import GuardedTransport

    n = {"c": 0}

    def handler(request):
        n["c"] += 1
        return httpx.Response(503 if n["c"] < 3 else 200, text="x")

    client = httpx.Client(transport=GuardedTransport(_policy(clock), httpx.MockTransport(handler)))
    assert client.get("https://svc.test/").status_code == 200
    assert n["c"] == 3


def test_httpx_returns_last_response_and_skips_post(clock: FakeClock) -> None:
    from devguard.integrations.httpx import GuardedTransport

    n = {"c": 0}

    def handler(request):
        n["c"] += 1
        return httpx.Response(503)

    client = httpx.Client(transport=GuardedTransport(_policy(clock, 2), httpx.MockTransport(handler)))
    assert client.get("https://svc.test/").status_code == 503
    assert n["c"] == 2
    assert client.post("https://svc.test/").status_code == 503
    assert n["c"] == 3
    client.close()


async def test_httpx_async_transport(clock: FakeClock) -> None:
    from devguard.integrations.httpx import AsyncGuardedTransport

    n = {"c": 0}

    def handler(request):
        n["c"] += 1
        if n["c"] == 1:
            raise httpx.ConnectError("refused")
        return httpx.Response(200)

    async with httpx.AsyncClient(
        transport=AsyncGuardedTransport(_policy(clock), httpx.MockTransport(handler))
    ) as client:
        assert (await client.get("https://svc.test/")).status_code == 200
        assert (await client.post("https://svc.test/")).status_code == 200


def test_requests_adapter(clock: FakeClock) -> None:
    requests = pytest.importorskip("requests")
    from devguard.integrations.requests import GuardedAdapter

    n = {"c": 0}

    class Fake(GuardedAdapter):
        pass

    def fake_send(self, request, **kw):
        n["c"] += 1
        r = requests.Response()
        r.status_code = 502 if n["c"] < 2 else 200
        r.request = request
        return r

    import requests.adapters as ra

    orig = ra.HTTPAdapter.send
    ra.HTTPAdapter.send = fake_send
    try:
        s = requests.Session()
        s.mount("https://", Fake(_policy(clock)))
        assert s.get("https://svc.test/").status_code == 200
        assert n["c"] == 2
        n["c"] = 10
        assert s.post("https://svc.test/").status_code == 200
    finally:
        ra.HTTPAdapter.send = orig


def test_httpx_honours_retry_after_header(clock: FakeClock) -> None:
    from devguard.integrations.httpx import GuardedTransport

    n = {"c": 0}

    def handler(request):
        n["c"] += 1
        if n["c"] == 1:
            return httpx.Response(429, headers={"Retry-After": "2"})
        return httpx.Response(200)

    policy = Policy(
        retry=Retry(RetryPolicy(max_attempts=3, base_delay=0.01, max_delay=5), clock=clock, random=Seq(1.0))
    )
    with httpx.Client(transport=GuardedTransport(policy, httpx.MockTransport(handler))) as client:
        assert client.get("https://svc.test/").status_code == 200
    assert clock.sleeps == [2.0]


def test_requests_retryable_status_parses_retry_after() -> None:
    requests = pytest.importorskip("requests")
    from devguard.integrations.requests import RetryableHTTPStatus

    r = requests.Response()
    r.status_code = 503
    r.headers["Retry-After"] = "7"
    assert RetryableHTTPStatus(r).retry_after == 7.0


@pytest.mark.filterwarnings("ignore:Using `httpx` with `starlette.testclient`")
def test_fastapi_app() -> None:
    fastapi = pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    app = fastapi.FastAPI()

    @app.get("/items/{item_id}")
    async def item(item_id: int) -> dict[str, int]:
        return {"id": item_id}

    app.add_middleware(DevGuardMiddleware, limiter=TokenBucket(2, 0.001))
    with TestClient(app) as c:
        assert c.get("/items/1").json() == {"id": 1}
        assert c.get("/items/2").status_code == 200
        r = c.get("/items/3")
        assert r.status_code == 429 and int(r.headers["retry-after"]) >= 1
