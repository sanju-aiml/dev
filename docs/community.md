# Community and adoption

This page is for maintainers. It describes how to run the project's community spaces and where
DevGuard can be genuinely useful. It does not claim any users, stars, downloads or endorsements,
and nothing here should be presented as if it had already happened.

## GitHub Discussions

Discussions are not enabled by default. A maintainer can turn them on under
**Settings > General > Features > Discussions**. Suggested categories:

| Category | Format | Use |
|---|---|---|
| Announcements | Announcement | Releases and breaking-change notices (maintainers post only) |
| Q&A | Question and answer | "How do I...?" questions; mark the accepted answer |
| Ideas | Open discussion | Feature proposals before they become issues |
| Show and tell | Open discussion | Real projects using DevGuard, posted by their authors |

Routing:

- Bugs with a reproduction go to Issues (the bug template asks for versions and a minimal example).
- Security reports never go to Discussions or Issues; follow [SECURITY.md](../SECURITY.md).
- When a Q&A thread shows a documentation gap, open a docs issue and link it.
- Convert an Ideas thread into an issue once there is agreement on the behaviour and the API.

## Where DevGuard fits

These are places where the library solves a concrete problem. Contributions there should be
examples or guides that stand on their own, not promotion.

- **Python HTTP clients**: `GuardedTransport` for httpx and `GuardedAdapter` for requests add
  retries with `Retry-After`, circuit breaking and rate limiting without changing call sites.
- **ASGI apps (FastAPI, Starlette)**: `DevGuardMiddleware` provides per-client rate limiting
  with `429` and `Retry-After`. The FastAPI path is covered by `test_fastapi_app`.
- **Node.js services**: Express middleware, a `fetch` wrapper and an axios adapter, with zero
  runtime dependencies.
- **Mixed Python and TypeScript stacks**: the same algorithms and request fingerprints in both
  languages, checked by the shared `spec/conformance.json`.

Integrations that are **not** provided or tested today: Django, Flask, aiohttp, Fastify, NestJS,
Koa, browser bundles, Deno and Bun. Do not describe them as supported until code and tests exist.

## Honest ways to grow adoption

- Keep the README quickstarts runnable; CI runs the examples on every push and pull request.
- Label approachable work with `good first issue` (see [good-first-issues.md](good-first-issues.md)).
- Answer questions and review pull requests promptly; record decisions in issues.
- Write short, accurate posts about specific problems the library solves (for example
  honouring `Retry-After`, or stale results in circuit breakers), with reproducible code.
- Publish benchmark numbers only with the method and environment in
  [performance.md](performance.md), and rerun them for each release.

Never post fabricated testimonials, star counts, download numbers, company logos or user
lists. If a project wants to be listed as a user, ask its maintainers to open a pull request
themselves.
