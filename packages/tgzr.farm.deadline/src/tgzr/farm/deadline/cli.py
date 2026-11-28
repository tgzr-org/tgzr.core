"""``tgzr-deadline``: install the TGZR event plugin into a Deadline repository."""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def install_plugin(repository: Path) -> Path:
    """Copy the event plugin to ``<repository>/custom/events/TGZR`` (with the logic as
    ``tgzr_events.py``); returns the folder."""
    if not (repository / "custom").is_dir():
        raise FileNotFoundError(f"{repository} is not a Deadline repository (no custom/ folder)")
    target = repository / "custom" / "events" / "TGZR"
    target.mkdir(parents=True, exist_ok=True)
    for name in ("TGZR.py", "TGZR.param"):
        shutil.copy2(HERE / "plugin" / "TGZR" / name, target / name)
    shutil.copy2(HERE / "events.py", target / "tgzr_events.py")
    return target


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="tgzr-deadline", description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    inst = sub.add_parser("install-plugin", help="copy the TGZR event plugin into a Deadline repository")
    inst.add_argument("repository", type=Path, help="the Deadline repository's root folder")
    args = p.parse_args(argv)
    try:
        folder = install_plugin(args.repository)
    except OSError as e:
        print(f"tgzr-deadline: {e}", file=sys.stderr)
        return 1
    print(f"installed the TGZR event plugin in {folder}; enable it in Deadline Monitor (Configure Events)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
