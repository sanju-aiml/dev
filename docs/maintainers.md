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

## Repository settings (one-time)
- **Dependency graph**: Settings > Code security > Dependency graph > Enable. Then add the
  repository variable `DEPENDENCY_REVIEW` = `true` (Settings > Secrets and variables > Actions >
  Variables) so the `dependency-review` job runs on pull requests. Until then the job is skipped,
  because GitHub's dependency review API returns 403 without the dependency graph.
- **Dependabot alerts and security updates**: Settings > Code security.
- **Branch protection on `main`**: require the CI and Security checks and one review.
- **`release` environment**: Settings > Environments, with a required reviewer; used by the
  publish jobs together with PyPI and npm trusted publishing.
- **Discussions** (optional): see community.md.
