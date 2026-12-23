/** Express-compatible middleware (no runtime dependency on express). */
import { StorageError } from "../errors.js";
import type { RateLimiter } from "../rateLimit.js";

interface Req {
  ip?: string;
  path?: string;
  socket?: { remoteAddress?: string };
}
interface Res {
  status(code: number): Res;
  set(field: string, value: string): Res;
  json(body: unknown): unknown;
}
type Next = (err?: unknown) => void;

export interface RateLimitMiddlewareOptions<R extends Req = Req> {
  limiter: Pick<RateLimiter<unknown>, "acquire">;
  /** Defaults to req.ip. Behind a proxy configure Express "trust proxy" or supply your own. */
  keyFn?: (req: R) => string;
  failOpen?: boolean;
  exemptPaths?: ReadonlySet<string>;
}

export function rateLimitMiddleware<R extends Req = Req>(options: RateLimitMiddlewareOptions<R>) {
  const keyFn = options.keyFn ?? ((req: R) => req.ip ?? req.socket?.remoteAddress ?? "unknown");
  return (req: R, res: Res, next: Next): void => {
    if (req.path && options.exemptPaths?.has(req.path)) return next();
    let decision;
    try {
      decision = options.limiter.acquire(keyFn(req));
    } catch (err) {
      if (err instanceof StorageError && options.failOpen) return next();
      if (err instanceof StorageError) {
        res.status(503).json({ error: "rate limiter unavailable" });
        return;
      }
      return next(err);
    }
    res.set("X-RateLimit-Limit", String(decision.limit));
    res.set("X-RateLimit-Remaining", String(Math.max(0, decision.remaining)));
    if (!decision.allowed) {
      res.set("Retry-After", String(Math.max(1, Math.ceil(decision.retryAfterMs / 1000))));
      res.status(429).json({ error: "rate limit exceeded" });
      return;
    }
    next();
  };
}
