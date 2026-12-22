# Integrations

## FastAPI / Starlette (any ASGI app)

```python
from devguard import AsyncBulkhead, TokenBucket
from devguard.integrations.asgi import DevGuardMiddleware

app.add_middleware(
    DevGuardMiddleware,
    limiter=TokenBucket(capacity=100, refill_rate=50),
    key_func=lambda scope: scope["client"][0],   # default; use a trusted header behind a proxy
    bulkhead=AsyncBulkhead(200, max_queue=100, max_wait=1.0),
    exempt_paths=frozenset({"/health"}),
    fail_open=False,   # StorageError -> 503 (fail closed) unless True
)
```

Rejections return `429` with `Retry-After`, `X-RateLimit-Limit`, `X-RateLimit-Remaining`;
a full bulkhead returns `503` with `Retry-After: 1`. Lifespan and websocket scopes pass through.

## HTTPX

```python
import httpx
from devguard.integrations.httpx import GuardedTransport, AsyncGuardedTransport
client = httpx.Client(transport=GuardedTransport(policy))
aclient = httpx.AsyncClient(transport=AsyncGuardedTransport(policy))
```

Idempotent methods (GET, HEAD, OPTIONS, PUT, DELETE) are run through the policy;
429/502/503/504 responses count as failures and are retried; after the last attempt the
last response is returned unchanged. POST and PATCH pass straight through.

## Requests

```python
import requests
from devguard.integrations.requests import GuardedAdapter
session = requests.Session()
session.mount("https://", GuardedAdapter(policy))
```

Same rules as HTTPX.

## Express

```ts
import { rateLimitMiddleware } from "@sanju-aiml/devguard/express";
app.set("trust proxy", 1);   // only if you are behind a proxy you trust
app.use(rateLimitMiddleware({ limiter: new TokenBucket(100, 50), exemptPaths: new Set(["/health"]) }));
```

## fetch

```ts
import { guardedFetch } from "@sanju-aiml/devguard/fetch";
const fetchWithPolicy = guardedFetch(new Policy<[]>({ retry: new Retry(), timeoutMs: 5000 }));
await fetchWithPolicy("https://api.example.com/items");
```

## axios

```ts
import axios from "axios";
import { axiosRetryIf, guardedAxiosAdapter } from "@sanju-aiml/devguard/axios";
const policy = new Policy<[]>({ retry: new Retry({ retryIf: axiosRetryIf }) });
const client = axios.create({ adapter: guardedAxiosAdapter(policy, axios.getAdapter(axios.defaults.adapter)) });
```

Network errors and 429/502/503/504 are retried; other HTTP errors are not (with `axiosRetryIf`).
The last `AxiosError` is thrown, not a `RetryError` wrapper.

## Not included in 1.0

Django, Fastify and NestJS integrations are on the [roadmap](../ROADMAP.md). The core
primitives work in those frameworks today by calling `policy.call` / `policy.execute`
from a view, hook or interceptor.
