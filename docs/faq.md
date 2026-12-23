# FAQ

**Why both Python and TypeScript?** Many teams run Python services next to Node services.
DevGuard gives them the same concepts, defaults and documented behaviour, checked by a
shared conformance fixture.

**Is it faster than library X?** Only measured comparisons are reported, in
[performance.md](performance.md), for narrow microbenchmarks. Library overhead is usually
tiny next to network latency; choose on behaviour and fit.

**Can I change the order of policy stages?** No. See [architecture.md](architecture.md#policy-execution-order).
Compose the primitives yourself if you need a different order.

**Is it production ready?** 1.0 has extensive tests, bounded memory, and an internal security
review, but no production users yet that we can point to. Evaluate it for your use case.

**Does it work across processes?** Rate limiting does with the Redis limiters (Python).
Circuit breakers, caches, single-flight and the default idempotency store are per process.

**Does it collect telemetry?** No. Events stay in your process unless you forward them.

**Why seconds in Python and milliseconds in TypeScript?** Each matches its runtime's conventions.
