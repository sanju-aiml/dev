#!/usr/bin/env bash
# Install a packed npm tarball into a fresh project and exercise ESM, CJS and subpath exports.
set -euo pipefail
tarball="$(realpath "$1")"
dir="$(mktemp -d)"
cd "$dir"
npm init -y >/dev/null
npm install --silent "$tarball"
cat > esm.mjs <<'JS'
import { Policy, Retry, CircuitBreaker, TokenBucket, VERSION } from "@sanju-aiml/devguard";
import { rateLimitMiddleware } from "@sanju-aiml/devguard/express";
import { guardedFetch } from "@sanju-aiml/devguard/fetch";
import { guardedAxiosAdapter } from "@sanju-aiml/devguard/axios";
let n = 0;
const p = new Policy({ retry: new Retry({ maxAttempts: 3, baseDelayMs: 0, maxDelayMs: 0 }), circuitBreaker: new CircuitBreaker() });
const r = await p.execute(async () => { if (++n < 2) throw new Error("x"); return "ok"; }, []);
if (r !== "ok" || !new TokenBucket(1, 1).acquire().allowed) throw new Error("esm smoke failed");
for (const f of [rateLimitMiddleware, guardedFetch, guardedAxiosAdapter]) if (typeof f !== "function") throw new Error("subpath export missing");
console.log("esm smoke OK", VERSION, process.version);
JS
cat > cjs.cjs <<'JS'
const { Cache, VERSION } = require("@sanju-aiml/devguard");
const { rateLimitMiddleware } = require("@sanju-aiml/devguard/express");
const c = new Cache(); c.set("k", 1);
if (c.get("k") !== 1 || typeof rateLimitMiddleware !== "function") throw new Error("cjs smoke failed");
console.log("cjs smoke OK", VERSION, process.version);
JS
node esm.mjs
node cjs.cjs
