#!/usr/bin/env python3
"""Check Markdown links in the repository.

Relative links must point at an existing file, and ``#anchors`` at an existing heading
(GitHub's slug rules). With ``--external``, http(s) links are also requested (HEAD, then
GET) and must not return an error. Exit status 1 lists every broken link.
"""

from __future__ import annotations

import argparse
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {"node_modules", ".git", "dist", ".venv", "venv", "htmlcov", "coverage"}
LINK = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
FENCE = re.compile(r"^\s*(```|~~~)")


def markdown_files() -> list[Path]:
    return sorted(
        p
        for p in ROOT.rglob("*.md")
        if not any(part in SKIP_DIRS for part in p.relative_to(ROOT).parts)
    )


def strip_code(text: str) -> list[str]:
    lines, in_fence = [], False
    for line in text.splitlines():
        if FENCE.match(line):
            in_fence = not in_fence
            lines.append("")
            continue
        lines.append("" if in_fence else re.sub(r"`[^`]*`", "", line))
    return lines


def slug(heading: str) -> str:
    text = re.sub(r"`([^`]*)`", r"\1", heading)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text).strip().lower()
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


def anchors(path: Path) -> set[str]:
    seen: dict[str, int] = {}
    result = set()
    for line in strip_code(path.read_text(encoding="utf-8")):
        m = HEADING.match(line)
        if not m:
            continue
        base = slug(m.group(2))
        n = seen.get(base, 0)
        seen[base] = n + 1
        result.add(base if n == 0 else f"{base}-{n}")
    return result


def _http_only_opener() -> urllib.request.OpenerDirector:
    """An opener that can only speak http(s): no file:, ftp: or data: handlers are installed."""
    opener = urllib.request.OpenerDirector()
    for handler in (
        urllib.request.ProxyHandler(),
        urllib.request.HTTPHandler(),
        urllib.request.HTTPSHandler(),
        urllib.request.HTTPRedirectHandler(),
        urllib.request.HTTPErrorProcessor(),
        urllib.request.HTTPDefaultErrorHandler(),
    ):
        opener.add_handler(handler)
    return opener


OPENER = _http_only_opener()


def check_external(url: str) -> str | None:
    if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
        return "not an http(s) URL"
    headers = {"User-Agent": "devguard-link-check"}
    for method in ("HEAD", "GET"):
        req = urllib.request.Request(url, method=method, headers=headers)
        try:
            with OPENER.open(req, timeout=15) as resp:
                if resp.status < 400:
                    return None
        except urllib.error.HTTPError as exc:
            if method == "GET" or exc.code not in (403, 405, 501):
                return f"HTTP {exc.code}"
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            return str(exc)
    return "unreachable"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--external", action="store_true", help="also request http(s) links"
    )
    args = parser.parse_args()
    broken: list[str] = []
    cache: dict[Path, set[str]] = {}
    external: dict[str, list[str]] = {}
    files = markdown_files()
    for md in files:
        for lineno, line in enumerate(strip_code(md.read_text(encoding="utf-8")), 1):
            for target in LINK.findall(line):
                where = f"{md.relative_to(ROOT)}:{lineno}"
                if target.startswith(("http://", "https://")):
                    external.setdefault(target, []).append(where)
                    continue
                if target.startswith("mailto:"):
                    continue
                path_part, _, anchor = target.partition("#")
                dest = md if not path_part else (md.parent / path_part).resolve()
                if not dest.exists():
                    broken.append(f"{where}: missing file {target}")
                    continue
                if anchor and dest.suffix == ".md":
                    found = cache.setdefault(dest, anchors(dest))
                    if anchor.lower() not in found:
                        broken.append(f"{where}: missing anchor {target}")
    if args.external:
        for url, places in sorted(external.items()):
            problem = check_external(url)
            if problem:
                broken.append(f"{places[0]}: {url} ({problem})")
    for line in broken:
        print(line)
    print(
        f"checked {len(files)} files, {len(external)} external links"
        f"{' requested' if args.external else ' not requested'}; {len(broken)} broken"
    )
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main())
