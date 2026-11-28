"""Check relative links in the repository's Markdown (``tgzr.tools.devops ci docs``).

Scans ``docs/``, the root ``README.md`` and ``AGENTS.md``, and every package's
``README.md``. A relative link must point to an existing file or folder, and a
``#fragment`` on a Markdown target must match one of its headings (GitHub's
slug rules). External links (``http:``, ``https:``, ``mailto:``) are not
fetched: CI must not depend on the network.

Usage: ``uv run python tools/check_links.py [paths...]``
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

LINK = re.compile(r"(?<!\!)\[[^\]]*\]\((<[^>]+>|[^)\s]+)(?:\s+\"[^\"]*\")?\)")
IMAGE = re.compile(r"\!\[[^\]]*\]\((<[^>]+>|[^)\s]+)(?:\s+\"[^\"]*\")?\)")
FENCE = re.compile(r"^(```|~~~)")
HEADING = re.compile(r"^#{1,6}\s+(.*?)\s*#*\s*$")
EXTERNAL = ("http://", "https://", "mailto:", "tel:", "ftp://")


def default_files(root: Path = ROOT) -> list[Path]:
    files = [root / "README.md", root / "AGENTS.md"]
    files += sorted((root / "docs").rglob("*.md")) if (root / "docs").is_dir() else []
    files += sorted(root.glob("packages/*/README.md"))
    return [f for f in files if f.is_file()]


def _strip_code(text: str, inline: bool = True) -> list[str]:
    """The lines outside fenced code blocks, with inline code removed if ``inline``."""
    out, in_fence = [], False
    for line in text.splitlines():
        if FENCE.match(line.strip()):
            in_fence = not in_fence
            out.append("")
            continue
        out.append("" if in_fence else re.sub(r"`[^`]*`", "", line) if inline else line)
    return out


def slug(heading: str) -> str:
    """GitHub's anchor for a heading: lower case, punctuation dropped, spaces to dashes."""
    text = re.sub(r"<[^>]+>", "", heading)
    text = re.sub(r"[`*_~]|\[([^\]]*)\]\([^)]*\)", lambda m: m.group(1) or "", text)
    text = text.strip().lower()
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


def anchors(md: Path) -> set[str]:
    seen: dict[str, int] = {}
    result = set()
    for line in _strip_code(md.read_text(encoding="utf-8"), inline=False):
        m = HEADING.match(line)
        if not m:
            continue
        base = slug(m.group(1))
        n = seen.get(base, 0)
        seen[base] = n + 1
        result.add(base if n == 0 else f"{base}-{n}")
    return result


def check_file(md: Path) -> list[str]:
    problems = []
    for lineno, line in enumerate(_strip_code(md.read_text(encoding="utf-8")), start=1):
        for match in [*LINK.finditer(line), *IMAGE.finditer(line)]:
            target = match.group(1).strip("<>")
            if target.startswith(EXTERNAL) or target.startswith("#") and not target[1:]:
                continue
            path_part, _, fragment = target.partition("#")
            dest = md if not path_part else (md.parent / path_part).resolve()
            where = f"{md.relative_to(ROOT) if md.is_relative_to(ROOT) else md}:{lineno}"
            if not dest.exists():
                problems.append(f"{where}: broken link {target!r} (no {path_part})")
                continue
            if fragment and dest.suffix == ".md" and fragment not in anchors(dest):
                problems.append(f"{where}: link {target!r}: no heading #{fragment} in {dest.name}")
    return problems


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    files = [Path(a).resolve() for a in args] if args else default_files()
    problems = [p for f in files for p in check_file(f)]
    for p in problems:
        print(p)
    print(f"{'error' if problems else 'ok'}: {len(files)} files, {len(problems)} broken links")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
