# Versioning and deprecation policy

- Both packages follow [Semantic Versioning](https://semver.org/) and release with the same
  version number. The release workflow refuses to build when the versions differ.
- **Public API** = names listed in [api-inventory.md](api-inventory.md), their documented
  parameters, error types, and behaviour documented in these docs or fixed by
  `spec/conformance.json`.
- **Patch** (1.0.x): bug fixes that do not change documented behaviour.
- **Minor** (1.x.0): new features and new optional parameters; deprecations announced.
- **Major** (x.0.0): removals or behaviour changes to the public API.

## Deprecation

1. Mark the feature deprecated in docs and CHANGELOG, and emit a `DeprecationWarning`
   (Python) or a one-time `process.emitWarning` (Node) where practical.
2. Keep it working for at least one minor release and at least 90 days.
3. Remove it only in the next major release, with a migration note.

## Supported runtimes

Python versions supported upstream (currently 3.10-3.14) and Node.js 18+ for the published
package. Dropping a runtime happens in a minor release with at least 30 days' notice in the CHANGELOG.
