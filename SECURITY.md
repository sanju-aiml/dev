# Security policy

## Supported versions

| Version | Supported |
|---|---|
| 1.0.x | yes |
| < 1.0 | no |

## Reporting a vulnerability

Please do **not** open a public issue for security problems.

Use GitHub's private vulnerability reporting:
**Security > Report a vulnerability** on https://github.com/sanju-aiml/devguard.
Include affected package (Python or TypeScript) and version, a description, and steps or
code to reproduce.

What to expect:

- Acknowledgement within 5 working days.
- An initial assessment within 14 days.
- A fix or mitigation plan for confirmed issues, and credit in the release notes unless
  you prefer otherwise.

This is a volunteer-maintained project; these are targets, not contractual guarantees.

## Scope

In scope: the `devguard-toolkit` Python package and the `@sanju-aiml/devguard` npm package,
including integrations. Out of scope: vulnerabilities in third-party dependencies (report
upstream), and misconfiguration such as cache keys that omit the caller's identity (see
docs/architecture.md), although we welcome documentation improvements.

## What has been reviewed

See [docs/security-audit.md](docs/security-audit.md). No review can guarantee the absence of
vulnerabilities; the 1.0 release has not had an external audit.
