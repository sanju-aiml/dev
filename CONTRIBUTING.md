# Contributing to DevGuard

Thanks for helping. Small, focused pull requests with tests are the fastest to review.

## Setup

```bash
git clone https://github.com/sanju-aiml/dev devguard && cd devguard

# Python
cd python && python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest && ruff check src tests && ruff format --check src tests && mypy

# TypeScript (Node.js 22+ for the dev toolchain; the package supports 18+)
cd ../typescript && npm ci
npm test && npm run lint && npm run typecheck && npm run build
```

## Rules for changes

- **Tests first.** Every behaviour change needs a test. Use `FakeClock` and injected random
  sources; do not add real `sleep`s when deterministic synchronization is possible.
- **Never weaken or delete a test to make CI green.** If a test is wrong, explain why in the PR.
- **Keep the languages in step.** If you change behaviour covered by `spec/conformance.json`,
  update the fixture and both implementations, or document the difference in
  `docs/architecture.md#language-differences`.
- **Bounded memory.** New stateful features need a size cap and a test that proves it.
- **No new runtime dependencies** in the core packages. Integrations may import optional ones lazily.
- **Public API.** Additions are fine; removals and renames follow [docs/versioning.md](docs/versioning.md)
  and must update `tests/test_public_api.py` / `test/publicApi.test.ts`.
- Commit messages follow Conventional Commits (`feat:`, `fix:`, `docs:`, `ci:`...).

## Where to start

[docs/good-first-issues.md](docs/good-first-issues.md) lists small, independently testable tasks.

## Reporting bugs

Use the bug report template. For security problems, follow [SECURITY.md](SECURITY.md) instead.

By contributing you agree that your contributions are licensed under the MIT License.
