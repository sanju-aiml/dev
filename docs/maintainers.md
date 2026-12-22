# Maintainer guide

## Reviewing pull requests
- CI and Security must pass. Never merge with a skipped or weakened test.
- Behaviour changes need tests in the affected language and, if shared, `spec/conformance.json`.
- New state needs a size bound and a test for it.
- Check docs and `CHANGELOG.md` (Unreleased section) are updated.

## Triage
- Label new issues `bug`, `enhancement`, `docs`, `question`, plus `python` / `typescript`.
- `good first issue` only for tasks with a clear test and one touched area (see good-first-issues.md).
- Security reports go through private advisories only.

## Onboarding contributors
- Point new contributors to CONTRIBUTING.md and one good first issue.
- Review within a week; if a PR stalls, offer to finish it with credit.

## Releases
Follow release-checklist.md. Publishing requires a manual workflow run and environment approval.
