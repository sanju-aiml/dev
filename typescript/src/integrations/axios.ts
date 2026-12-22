/**
 * Axios adapter wrapper: `axios.create({ adapter: guardedAxiosAdapter(policy, axios.getAdapter(axios.defaults.adapter)) })`.
 * No runtime dependency on axios; types are structural.
 */
import { RetryError } from "../errors.js";
import type { Policy } from "../policy.js";

interface AxiosLikeConfig {
  method?: string;
  signal?: AbortSignal | unknown;
  [k: string]: unknown;
}
interface AxiosLikeResponse {
  status: number;
  [k: string]: unknown;
}
type Adapter = (config: AxiosLikeConfig) => Promise<AxiosLikeResponse>;

const IDEMPOTENT = new Set(["get", "head", "options", "put", "delete"]);
const STATUSES = new Set([429, 502, 503, 504]);

function retryableStatus(err: unknown): number | undefined {
  const status = (err as { response?: { status?: unknown } })?.response?.status;
  return typeof status === "number" && STATUSES.has(status) ? status : undefined;
}

export function guardedAxiosAdapter(policy: Policy<[]>, adapter: Adapter): Adapter {
  return async (config) => {
    if (!IDEMPOTENT.has((config.method ?? "get").toLowerCase())) return adapter(config);
    return policy.execute(async (signal) => {
      try {
        return await adapter(signal ? { ...config, signal } : config);
      } catch (err) {
        // Network errors (no response) and retryable statuses propagate so retry sees them;
        // other HTTP errors are marked so the breaker can ignore them if configured.
        if (retryableStatus(err) === undefined && (err as { response?: unknown })?.response) {
          (err as { devguardNonRetryable?: boolean }).devguardNonRetryable = true;
        }
        throw err;
      }
    }, []).catch((err: unknown) => {
      // Surface the last AxiosError rather than the RetryError wrapper, as axios users expect.
      throw err instanceof RetryError ? err.lastError : err;
    });
  };
}

/** Use as `new Retry({ retryIf: axiosRetryIf })` to skip non-retryable HTTP errors. */
export function axiosRetryIf(err: unknown): boolean {
  return !(err as { devguardNonRetryable?: boolean })?.devguardNonRetryable;
}
