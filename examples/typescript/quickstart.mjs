// Quickstart: protect a flaky async dependency. Build the package first: (cd typescript && npm run build)
import { CircuitBreaker, Policy, Retry } from "../../typescript/dist/esm/index.js";

let calls = 0;
let seed = 7;
const random = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);

async function fetchPrice(signal, sku) {
  calls++;
  if (signal?.aborted) throw signal.reason;
  if (random() < 0.5) throw new Error("upstream reset the connection");
  return { sku, price: 9.99 };
}

const policy = new Policy({
  retry: new Retry({ maxAttempts: 4, baseDelayMs: 10, maxDelayMs: 50 }),
  circuitBreaker: new CircuitBreaker({ name: "prices", failureThreshold: 5, recoveryTimeoutMs: 1000 }),
  timeoutMs: 2000,
});

const result = await policy.execute(fetchPrice, ["sku-123"]);
console.log(`price=${result.price} after ${calls} attempt(s); health=${JSON.stringify(policy.health())}`);
