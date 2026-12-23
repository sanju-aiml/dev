# Release checklist

1. [ ] `CHANGELOG.md` has an entry for the version with the date.
2. [ ] Versions match: `python/pyproject.toml`, `python/src/devguard/__init__.py`,
       `typescript/package.json`, `typescript/src/index.ts` (`VERSION`), and the public API tests.
3. [ ] CI and Security workflows are green on `main`.
4. [ ] `docs/api-inventory.md` matches the exports (the public API tests enforce this).
5. [ ] Run `Release` workflow with `publish=false`; download artifacts; check `SHA256SUMS`.
6. [ ] Install the wheel and tarball in clean environments (`scripts/smoke-python.sh`, `scripts/smoke-npm.sh`).
7. [ ] Configure trusted publishing on PyPI and npm for this repository and the `release` environment (first release only).
8. [ ] Run `Release` with `publish=true`; a second maintainer approves the `release` environment.
9. [ ] Tag the commit `vX.Y.Z` and create GitHub release notes from the CHANGELOG.
10. [ ] Verify `pip install devguard-toolkit==X.Y.Z` and `npm install @sanju-aiml/devguard@X.Y.Z`.
