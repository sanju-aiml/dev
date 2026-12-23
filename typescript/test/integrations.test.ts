import { describe, expect, it } from "vitest";
import express from "express";
import axios, { AxiosError, type AxiosResponse, type InternalAxiosRequestConfig } from "axios";
import type { AddressInfo } from "node:net";
import { FakeClock, Policy, Retry, StorageError, TokenBucket } from "../src/index.js";
import { rateLimitMiddleware } from "../src/integrations/express.js";
import { guardedFetch } from "../src/integrations/fetch.js";
import { axiosRetryIf, guardedAxiosAdapter } from "../src/integrations/axios.js";
import { seq } from "./helpers.js";

async function withServer(app: express.Express, fn: (base: string) => Promise<void>) {
  const server = app.listen(0, "127.0.0.1");
  await new Promise((r) => server.once("listening", r));
  try {
    await fn(`http://127.0.0.1:${(server.address() as AddressInfo).port}`);
  } finally {
    await new Promise((r) => server.close(r));
  }
}

describe("express middleware", () => {
  it("returns 429 with Retry-After, exempts paths", async () => {
    const app = express();
    app.use(rateLimitMiddleware({ limiter: new TokenBucket(1, 0.5), exemptPaths: new Set(["/health"]) }));
    app.get("/", (_q, s) => void s.send("ok"));
    app.get("/health", (_q, s) => void s.send("ok"));
    await withServer(app, async (base) => {
      expect((await fetch(base)).status).toBe(200);
      const r = await fetch(base);
      expect(r.status).toBe(429);
      expect(r.headers.get("retry-after")).toBe("2");
      expect((await fetch(`${base}/health`)).status).toBe(200);
      expect((await fetch(`${base}/health`)).status).toBe(200);
    });
  });

  it("fails closed or open on storage errors and forwards other errors", () => {
    const broken = { acquire: () => { throw new StorageError("down"); } };
    const res = { code: 0, status(c: number) { this.code = c; return this; }, set() { return this; }, json() { return undefined; } };
    let nexted: unknown = "no";
    rateLimitMiddleware({ limiter: broken })({}, res, () => (nexted = "yes"));
    expect(res.code).toBe(503);
    rateLimitMiddleware({ limiter: broken, failOpen: true })({}, res, (e?: unknown) => (nexted = e));
    expect(nexted).toBeUndefined();
    rateLimitMiddleware({ limiter: { acquire: () => { throw new TypeError("bug"); } } })({}, res, (e?: unknown) => (nexted = e));
    expect(nexted).toBeInstanceOf(TypeError);
  });
});

describe("fetch wrapper", () => {
  it("retries 5xx for GET, returns last response, passes POST through", async () => {
    let n = 0;
    const fake = (async () => new Response("x", { status: ++n < 3 ? 503 : 200 })) as typeof fetch;
    const f = guardedFetch(new Policy<[]>({ retry: new Retry({ maxAttempts: 3, clock: new FakeClock(), random: seq(0) }) }), { fetch: fake });
    expect((await f("https://svc.test/")).status).toBe(200);
    expect(n).toBe(3);
    let posts = 0;
    const countPost = (async () => { posts++; return new Response("x", { status: 503 }); }) as typeof fetch;
    const g = guardedFetch(new Policy<[]>({ retry: new Retry({ maxAttempts: 2, clock: new FakeClock(), random: seq(0) }) }), { fetch: countPost });
    expect((await g("https://svc.test/")).status).toBe(503);
    expect(posts).toBe(2);
    expect((await g("https://svc.test/", { method: "POST" })).status).toBe(503);
    expect(posts).toBe(3);
  });

  it("honours Retry-After on retryable responses", async () => {
    let n = 0;
    const fake = (async () =>
      ++n === 1 ? new Response("", { status: 429, headers: { "Retry-After": "2" } }) : new Response("ok")) as typeof fetch;
    const clock = new FakeClock();
    const f = guardedFetch(new Policy<[]>({ retry: new Retry({ maxAttempts: 3, baseDelayMs: 10, maxDelayMs: 5000, clock, random: seq(1) }) }), { fetch: fake });
    expect((await f("https://svc.test/")).status).toBe(200);
    expect(clock.sleeps).toEqual([2000]);
  });

  it("forwards abort signals to fetch", async () => {
    let seen: AbortSignal | undefined;
    const fake = (async (_i: RequestInfo | URL, init?: RequestInit) => { seen = init?.signal ?? undefined; return new Response("ok"); }) as typeof fetch;
    const ac = new AbortController();
    await guardedFetch(new Policy<[]>({ timeoutMs: 1000 }), { fetch: fake })("https://svc.test/", { signal: ac.signal });
    expect(seen).toBeInstanceOf(AbortSignal);
  });
});

describe("axios adapter", () => {
  it("retries network errors and 503, surfaces last AxiosError, skips POST", async () => {
    let n = 0;
    const adapter = async (config: InternalAxiosRequestConfig): Promise<AxiosResponse> => {
      n++;
      if (n === 1) throw new AxiosError("ECONNRESET", "ECONNRESET", config);
      if (n === 2) throw new AxiosError("unavailable", "ERR_BAD_RESPONSE", config, null, { status: 503, data: "", statusText: "", headers: {}, config });
      return { status: 200, data: "ok", statusText: "OK", headers: {}, config };
    };
    const policy = new Policy<[]>({ retry: new Retry({ maxAttempts: 3, clock: new FakeClock(), random: seq(0), retryIf: axiosRetryIf }) });
    const client = axios.create({ adapter: guardedAxiosAdapter(policy, adapter) });
    expect((await client.get("https://svc.test/")).data).toBe("ok");
    expect(n).toBe(3);

    let m = 0;
    const notFound = async (config: InternalAxiosRequestConfig): Promise<AxiosResponse> => {
      m++;
      throw new AxiosError("nf", "ERR_BAD_REQUEST", config, null, { status: 404, data: "", statusText: "", headers: {}, config });
    };
    // Regression: the documented form type-checks against axios's own types without casts.
    const real = axios.create({ adapter: guardedAxiosAdapter(policy, axios.getAdapter(axios.defaults.adapter)) });
    expect(typeof real.get).toBe("function");

    let r = 0;
    const limited = async (config: InternalAxiosRequestConfig): Promise<AxiosResponse> => {
      if (++r === 1) throw new AxiosError("limited", "ERR_BAD_REQUEST", config, null, { status: 429, data: "", statusText: "", headers: { "retry-after": "3" }, config });
      return { status: 200, data: "ok", statusText: "OK", headers: {}, config };
    };
    const clock = new FakeClock();
    const p3 = new Policy<[]>({ retry: new Retry({ maxAttempts: 3, baseDelayMs: 10, maxDelayMs: 5000, clock, random: seq(1), retryIf: axiosRetryIf }) });
    expect((await axios.create({ adapter: guardedAxiosAdapter(p3, limited) }).get("https://svc.test/")).data).toBe("ok");
    expect(clock.sleeps).toEqual([3000]);

    const c2 = axios.create({ adapter: guardedAxiosAdapter(policy, notFound) });
    const err = await c2.get("https://svc.test/").catch((e) => e);
    expect(err).toBeInstanceOf(AxiosError);
    expect(m).toBe(1);
    await c2.post("https://svc.test/").catch(() => undefined);
    expect(m).toBe(2);
  });
});
